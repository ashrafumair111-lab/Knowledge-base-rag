"""Browser tests for the chat UI. External services are faked (conftest); /upload, /api and
/api/stream are mocked with page.route wherever a test needs an exact server answer."""
import json
import re
import threading
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk
from playwright.sync_api import expect

NOT_FOUND = "I don't know from uploaded PDF."
TXT = {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"hello world"}


# Helper: (event, data) pairs ko text/event-stream body text me badlo.
# Har event "event: ..." + "data: <json>" block banta hai; mock stream jawab isi se bante hain.
def sse(*events):
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events)


# Helper: kamyab stream body banao: ek token (text), phir sources, phir done.
# Default text "Hello there" aur sources khali.
def stream_ok(text="Hello there", sources=()):
    return sse(("token", {"text": text}), ("sources", {"sources": list(sources)}), ("done", {}))


# Helper: browser me /api/stream ko page.route se fake jawab (body, status) do.
# seen list di ho to har request usme save hoti hai, taa ke test headers/body check kare.
def mock_stream(page, body=None, status=200, seen=None):
    # Route handler: request seen me save karo (agar diya ho).
    # Phir event-stream content-type ke saath fake body aur status se fulfill karo.
    def handle(route):
        if seen is not None:
            seen.append(route.request)
        route.fulfill(status=status, body=body, headers={"content-type": "text/event-stream"})

    page.route("**/api/stream", handle)


# Helper: browser me /upload ko fake JSON (status, source, chunks) se mock karo.
# Asli ingest nahi hota; seen di ho to requests usme save hoti hain.
def mock_upload(page, status="ingested", source="notes.txt", chunks=3, seen=None):
    # Route handler: request seen me save karo (agar diya ho).
    # Phir fake upload JSON (status, source, chunks, sha256) se jawab do.
    def handle(route):
        if seen is not None:
            seen.append(route.request)
        route.fulfill(json={"status": status, "source": source, "chunks": chunks, "sha256": "x"})

    page.route("**/upload", handle)


# Fixture: live app ka page kholo; page errors aur console errors page.errors me jama karo.
# Google Fonts stub hai taa ke test offline chalein; pehli /session/files call tak wait karta hai.
@pytest.fixture
def app(page, live_url):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    # keep tests offline: the Google Fonts stylesheet is stubbed
    page.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(body="", content_type="text/css"))
    page.errors = errors
    page.goto(live_url)
    page.wait_for_load_state("networkidle")  # the first /session/files call has finished
    return page


# Helper: chat input me sawal likho aur send button dabao.
# Default sawal "What is this?" hai.
def ask(page, text="What is this?"):
    page.fill("#chat-input", text)
    page.click("#send-btn")


# --- page shell -------------------------------------------------------------

# Check karo ke page par title, sidebar aur sheet dikhte hain.
# Heading, "Files in this session", "0 files" aur sheet ka shuru wala text visible ho.
def test_page_shows_title_sidebar_and_sheet(app):
    expect(app.get_by_role("heading", name="Ask your documents")).to_be_visible()
    expect(app.get_by_text("Files in this session")).to_be_visible()
    expect(app.locator("#file-count")).to_have_text("0 files")
    expect(app.locator("#sheet-sub")).to_have_text("Add a file first, then ask about it in plain words.")


# Check karo ke page load par console me koi error nahi.
# Network idle hone ke baad app fixture ki errors list khali honi chahiye.
def test_page_loads_without_console_errors(app):
    app.wait_for_load_state("networkidle")
    assert app.errors == []


# Check karo ke CSS aur JS files serve hoti hain.
# /static/style.css aur /static/app.js dono ki request ok ho.
def test_static_assets_are_served(app, live_url):
    for path in ("/static/style.css", "/static/app.js"):
        assert app.request.get(live_url + path).ok


# Check karo ke pehli visit par khali state aur teen example sawal dikhte hain.
# "Start with a document..." heading visible ho aur .tip teen hon.
def test_first_visit_shows_empty_state_with_three_example_questions(app):
    expect(app.get_by_role("heading", name="Start with a document, then ask a question.")).to_be_visible()
    expect(app.locator(".tip")).to_have_count(3)


# Check karo ke example sawal click se input bharta hai, bhejta nahi.
# Pehli tip click: input me chapter 3 wala sawal aaye, koi user bubble na bane.
def test_example_question_fills_the_input_without_sending(app):
    app.locator(".tip").first.click()
    expect(app.locator("#chat-input")).to_have_value("What are the main points of chapter 3?")
    expect(app.locator(".bubble.user")).to_have_count(0)


# --- upload + file list -----------------------------------------------------

# Check karo ke file chunne se upload button on ho aur clear se reset ho.
# Shuru me button disabled; notes.txt chunne par enabled + label; clear par wapas disabled.
def test_choosing_a_file_enables_upload_and_clear_resets_it(app):
    expect(app.locator("#upload-btn")).to_be_disabled()
    app.set_input_files("#file-input", TXT)
    expect(app.locator("#upload-btn")).to_be_enabled()
    expect(app.locator("#file-label-text")).to_have_text("notes.txt")
    app.click("#file-clear")
    expect(app.locator("#upload-btn")).to_be_disabled()
    expect(app.locator("#file-label-text")).to_have_text("Choose file…")


# Check karo ke upload ke baad file row, passages count aur status badge dikhte hain.
# Har status (ingested/overwritten/skipped) ke liye sahi badge, "4 passages" aur "1 file" ho.
@pytest.mark.parametrize(
    "status, badge",
    [("ingested", "Added"), ("overwritten", "Updated"), ("skipped", "Already added")],
)
def test_upload_adds_a_file_row_with_passages_and_status_badge(app, status, badge):
    mock_upload(app, status=status, chunks=4)
    app.set_input_files("#file-input", TXT)
    app.click("#upload-btn")
    row = app.locator(".file-row")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("notes.txt")
    expect(row).to_contain_text("4 passages")
    expect(row.locator(".badge")).to_have_text(badge)
    expect(app.locator("#file-count")).to_have_text("1 file")
    expect(app.locator("#sheet-sub")).to_contain_text("4 passages in all")


# Check karo ke same naam dobara upload par row update hoti hai, duplicate nahi.
# notes.txt do baar upload karo; .file-row sirf ek honi chahiye.
def test_reuploading_same_name_updates_the_row_instead_of_duplicating(app):
    mock_upload(app, chunks=2)
    for _ in range(2):
        app.set_input_files("#file-input", TXT)
        app.click("#upload-btn")
        expect(app.locator("#upload-btn")).to_be_enabled()
    expect(app.locator(".file-row")).to_have_count(1)


# Check karo ke upload error status line me dikhta hai.
# /upload 400 "Uploaded file is empty" de to wahi text dikhe aur koi file row na bane.
def test_upload_error_is_shown_in_the_status_line(app):
    app.route("**/upload", lambda r: r.fulfill(status=400, json={"detail": "Uploaded file is empty"}))
    app.set_input_files("#file-input", TXT)
    app.click("#upload-btn")
    expect(app.locator("#upload-status")).to_have_text("Uploaded file is empty")
    expect(app.locator(".file-row")).to_have_count(0)


# Check karo ke file drag karne par drop card highlight hota hai.
# dragover event par "dragover" class lage aur dragleave par hat jaye.
def test_drag_over_highlights_the_drop_card(app):
    app.dispatch_event("#dropzone", "dragover")
    expect(app.locator("#dropzone")).to_have_class(re.compile("dragover"))
    app.dispatch_event("#dropzone", "dragleave")
    expect(app.locator("#dropzone")).not_to_have_class(re.compile("dragover"))


# Check karo ke file drop karne se upload ho jati hai.
# JavaScript se DataTransfer ke saath drop event bhejo; ek file row ban jaye.
def test_dropping_a_file_uploads_it(app):
    mock_upload(app)
    app.evaluate(
        """() => {
          const dt = new DataTransfer();
          dt.items.add(new File(['hello'], 'dropped.txt', {type: 'text/plain'}));
          document.getElementById('dropzone').dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
        }"""
    )
    expect(app.locator(".file-row")).to_have_count(1)


# Check karo ke attach button ek hi step me file chunta aur upload karta hai.
# Attach click se file chooser khule, file set karte hi upload ho kar row ban jaye.
def test_attach_button_picks_and_uploads_in_one_step(app):
    mock_upload(app)
    with app.expect_file_chooser() as chooser:
        app.click("#attach-btn")
    chooser.value.set_files(TXT)
    expect(app.locator(".file-row")).to_have_count(1)


# Check karo ke bari file pehle presign try kare, phir normal upload par aa jaye.
# 5MB file: /presign 404 (S3 nahi) deta hai, phir /upload; order ["presign", "upload"] ho.
def test_big_file_tries_presign_then_falls_back_to_plain_upload(app):
    seen = []
    app.route("**/presign", lambda r: (seen.append("presign"), r.fulfill(status=404, json={"detail": "no s3"}))[1])
    mock_upload(app, source="big.txt")
    app.on("request", lambda r: seen.append("upload") if r.url.endswith("/upload") else None)
    app.set_input_files("#file-input", {"name": "big.txt", "mimeType": "text/plain", "buffer": b"x" * (5 * 1024 * 1024)})
    app.click("#upload-btn")
    expect(app.locator(".file-row")).to_have_count(1)
    assert seen == ["presign", "upload"]


# --- chat: flow guards ------------------------------------------------------

# Check karo ke requests server cookie use karti hain, client ka session id nahi.
# Upload aur chat dono requests me X-Session-Id header na ho aur kb_sid cookie ho.
# Isse browser khud apna session id nahi chun sakta (security).
def test_requests_use_the_server_cookie_not_a_client_chosen_session_id(app):
    seen = []
    mock_upload(app, seen=seen)
    mock_stream(app, stream_ok(), seen=seen)
    app.set_input_files("#file-input", TXT)
    app.click("#upload-btn")
    ask(app)
    expect(app.locator(".bubble.bot")).to_have_text("Hello there")
    assert len(seen) == 2
    assert all("x-session-id" not in r.headers for r in seen)
    assert all("kb_sid=" in r.headers.get("cookie", "") for r in seen)


# Check karo ke send button se user bubble aur bot jawab dikhte hain.
# "Hi" bhejo: user bubble "Hi", bot "Hello there"; empty state aur typing bubble gayab ho.
def test_send_with_button_renders_user_bubble_and_bot_card(app):
    mock_stream(app, stream_ok("Hello there"))
    ask(app, "Hi")
    expect(app.locator(".bubble.user")).to_have_text("Hi")
    expect(app.locator(".bubble.bot")).to_have_text("Hello there")
    expect(app.locator(".empty-state")).to_have_count(0)
    expect(app.locator(".bubble.typing")).to_have_count(0)


# Check karo ke Enter bhejta hai aur Shift+Enter nayi line daalta hai.
# Shift+Enter se do lines likho, phir Enter; user bubble me dono lines aayein.
def test_enter_sends_and_shift_enter_adds_a_newline(app):
    mock_stream(app, stream_ok())
    app.fill("#chat-input", "line one")
    app.press("#chat-input", "Shift+Enter")
    app.keyboard.type("line two")
    assert app.input_value("#chat-input") == "line one\nline two"
    app.press("#chat-input", "Enter")
    expect(app.locator(".bubble.user")).to_have_text("line one\nline two")


# Check karo ke khali sawal nahi bheja jata.
# Sirf spaces likh kar Enter: koi stream request na jaye aur user bubble na bane.
def test_blank_question_is_not_sent(app):
    seen = []
    mock_stream(app, stream_ok(), seen=seen)
    app.fill("#chat-input", "   ")
    app.press("#chat-input", "Enter")
    app.wait_for_timeout(200)
    assert seen == [] and app.locator(".bubble.user").count() == 0


# Check karo ke history bheji jati hai aur usme poora streamed jawab hota hai.
# Do sawal bhejo; doosri request ki history me user "one", assistant "First answer", user "two".
def test_history_is_sent_and_holds_the_full_streamed_answer(app):
    seen = []
    mock_stream(app, stream_ok("First answer"), seen=seen)
    ask(app, "one")
    expect(app.locator(".bubble.bot")).to_have_text("First answer")
    expect(app.locator("#send-btn")).to_be_enabled()
    ask(app, "two")
    expect(app.locator(".bubble.user")).to_have_count(2)
    history = json.loads(seen[1].post_data)["history"]
    assert history == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "First answer"},
        {"role": "user", "content": "two"},
    ]


# Check karo ke sources "From" chips ban kar dikhte hain.
# Stream do sources (a.pdf, b.md) de; do .source-chip aur "From" label dikhe.
def test_sources_show_as_from_chips_without_duplicates(app):
    mock_stream(app, stream_ok("Answer", sources=["a.pdf", "b.md"]))
    ask(app)
    chips = app.locator(".source-chip")
    expect(chips).to_have_count(2)
    expect(chips.first).to_contain_text("a.pdf")
    expect(app.locator(".sources")).to_contain_text("From")


# Check karo ke sources na hon to koi chip nahi dikhta.
# Khali sources wale jawab me bot bubble ho lekin .sources element na ho.
def test_no_sources_means_no_chips(app):
    mock_stream(app, stream_ok("Answer"))
    ask(app)
    expect(app.locator(".bubble.bot")).to_be_visible()
    expect(app.locator(".sources")).to_have_count(0)


# Check karo ke "don't know" jawab peela callout banta hai, card ya chips nahi.
# Stream "I don't know from uploaded PDF." de (sources ke saath bhi): callout dikhe,
# bot bubble aur source chips na hon.
def test_not_found_answer_becomes_a_yellow_callout_not_a_card(app):
    mock_stream(app, sse(("token", {"text": "I don't know "}), ("token", {"text": "from uploaded PDF."}), ("sources", {"sources": ["a.pdf"]}), ("done", {})))
    ask(app)
    expect(app.locator(".callout")).to_contain_text("I could not find that in your documents")
    expect(app.locator(".bubble.bot")).to_have_count(0)
    expect(app.locator(".source-chip")).to_have_count(0)


# Check karo ke Markdown jawab formatted text (bold, list, code) me dikhta hai.
# Bot bubble me <strong>, do <li> aur <code> bane, aur "**" text me na dikhe.
def test_markdown_answer_is_rendered_as_formatted_text(app):
    mock_stream(app, stream_ok("**Handshake** steps:\n\n1. SYN\n2. SYN-ACK\n\nUse `ACK` last."))
    ask(app)
    bot = app.locator(".bubble.bot")
    expect(bot.locator("strong")).to_have_text("Handshake")
    expect(bot.locator("ol > li")).to_have_count(2)
    expect(bot.locator("code")).to_have_text("ACK")
    expect(bot).not_to_contain_text("**")


# Check karo ke Markdown links nayi tab me safe tareeqe (noopener) se khulte hain.
# Link par target="_blank" aur rel="noopener noreferrer" ho, taa ke nayi tab is page ko na chhoo sake.
def test_markdown_links_open_safely_in_a_new_tab(app):
    mock_stream(app, stream_ok("See [the spec](https://example.com/spec)."))
    ask(app)
    link = app.locator(".bubble.bot a")
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", "noopener noreferrer")


# Check karo ke jawab ke HTML se scripts, handlers aur javascript links hat jate hain.
# Jawab me img onerror, <script> aur javascript: link bhejo; koi na bache aur window.__pwned
# set na ho (XSS se bachao).
def test_answer_html_is_sanitized_scripts_handlers_and_js_links_are_removed(app):
    mock_stream(app, stream_ok(
        "ok <img src=x onerror=window.__pwned=1> <script>window.__pwned=2</script> [bad](javascript:window.__pwned=3)"
    ))
    ask(app)
    bot = app.locator(".bubble.bot")
    expect(bot).to_contain_text("ok")
    expect(bot.locator("img, script")).to_have_count(0)
    expect(bot.locator("a[href^='javascript']")).to_have_count(0)
    app.wait_for_timeout(200)
    assert app.evaluate("window.__pwned") is None


# Check karo ke stream ke beech adhoora Markdown page nahi torta.
# Pehle "**half bol" dikhe, phir baqi aane par poora "half bold" <strong> ban jaye.
def test_partial_markdown_while_streaming_does_not_break_the_page(app, app_env):
    m, _ = app_env
    release = threading.Event()

    # Fake stream: "**half bol" do, release event ka intezar karo (5s tak), phir "d** done" do.
    # Isse test beech ki halat (adhoora bold) dekh sakta hai.
    def slow(messages):
        yield AIMessageChunk(content="**half bol")
        release.wait(5)
        yield AIMessageChunk(content="d** done")

    m.llm.stream = slow
    ask(app)
    expect(app.locator(".bubble.bot")).to_contain_text("half bol")
    release.set()
    expect(app.locator(".bubble.bot strong")).to_have_text("half bold")


# Check karo ke typing indicator chhota bubble hai, poori chaurai ki bar nahi.
# /api/stream kabhi jawab nahi deta, typing bubble dikhta rehta hai; chaurai 120px se kam ho.
def test_typing_indicator_is_a_small_bubble_not_a_full_width_bar(app):
    app.route("**/api/stream", lambda r: None)  # never answers -> typing stays visible
    ask(app)
    typing = app.locator(".bubble.typing")
    expect(typing).to_be_visible()
    box = typing.bounding_box()
    assert box["width"] < 120, box


# Check karo ke prompt English aur Markdown jawab maangta hai.
# /api call ke baad FakeLLM ke system message me "English" aur "Markdown" dono hon.
def test_prompt_asks_for_english_markdown_answers(app_env):
    m, client = app_env
    client.post("/api", json={"input": "q"})
    system = m.llm.calls[0][0]["content"]
    assert "English" in system and "Markdown" in system


# --- chat: streaming --------------------------------------------------------

# Check karo ke jawab stream hote waqt hi tokens dikhte hain.
# Pehle "Hel" dikhe aur send button disabled ho; release ke baad "Hello" aur button enabled.
def test_tokens_appear_while_the_answer_is_still_streaming(app, app_env):
    m, _ = app_env
    release = threading.Event()

    # Fake stream: "Hel" do, release event ka intezar karo (5s tak), phir "lo" do.
    # Isse test stream ke beech wali halat check kar sakta hai.
    def slow(messages):
        yield AIMessageChunk(content="Hel")
        release.wait(5)
        yield AIMessageChunk(content="lo")

    m.llm.stream = slow
    ask(app)
    expect(app.locator(".bubble.bot")).to_have_text("Hel")
    expect(app.locator("#send-btn")).to_be_disabled()
    release.set()
    expect(app.locator(".bubble.bot")).to_have_text("Hello")
    expect(app.locator("#send-btn")).to_be_enabled()


# Check karo ke asli backend ka jawab end-to-end stream hota hai.
# Koi route mock nahi: app ka /api/stream FakeLLM se "fake answer" laata hai aur bubble me dikhe.
def test_real_backend_answer_streams_end_to_end(app):
    ask(app)
    expect(app.locator(".bubble.bot")).to_have_text("fake answer")


# Check karo ke stream endpoint na mile to normal /api par fallback hota hai.
# /api/stream 404 aur /api "Plain answer" + ek source de; jawab aur ek chip dikhe.
def test_falls_back_to_plain_api_when_stream_endpoint_is_unavailable(app):
    app.route("**/api/stream", lambda r: r.fulfill(status=404, json={"detail": "Not Found"}))
    app.route("**/api", lambda r: r.fulfill(json={"content": "Plain answer", "sources": ["a.pdf"]}))
    ask(app)
    expect(app.locator(".bubble.bot")).to_have_text("Plain answer")
    expect(app.locator(".source-chip")).to_have_count(1)


# Check karo ke stream error event error callout dikhata hai aur input free karta hai.
# Ek token ke baad error event: callout me detail dikhe aur send button phir enabled ho.
def test_stream_error_event_shows_an_error_callout_and_frees_the_input(app):
    mock_stream(app, sse(("token", {"text": "par"}), ("error", {"detail": "Answer generation failed."})))
    ask(app)
    expect(app.locator(".callout.error")).to_have_text("Answer generation failed.")
    expect(app.locator("#send-btn")).to_be_enabled()


# Check karo ke server error par error callout dikhta hai.
# /api/stream aur /api dono 500 "boom" dein; callout me "boom" aur send button enabled.
def test_server_error_shows_an_error_callout(app):
    app.route("**/api/stream", lambda r: r.fulfill(status=500, json={"detail": "boom"}))
    app.route("**/api", lambda r: r.fulfill(status=500, json={"detail": "boom"}))
    ask(app)
    expect(app.locator(".callout.error")).to_have_text("boom")
    expect(app.locator("#send-btn")).to_be_enabled()


# --- phone ------------------------------------------------------------------

# Fixture: phone size (390x844) viewport par live app kholo.
# Google Fonts stub (offline); phone tests isse layout aur touch size check karte hain.
@pytest.fixture
def phone(page, live_url):
    page.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(body="", content_type="text/css"))
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(live_url)
    return page


# Check karo ke phone par horizontal scroll nahi aata.
# Page ki scrollWidth window ki chaurai se zyada na ho.
def test_phone_has_no_horizontal_scroll(phone):
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


# Check karo ke phone par sidebar chhupa rehta hai jab tak Files button na dabe.
# Files toggle se sidebar khule (aria-expanded true) aur Escape se phir band ho.
def test_phone_hides_sidebar_until_files_button_opens_it(phone):
    expect(phone.locator("#side")).to_be_hidden()
    phone.click("#files-toggle")
    expect(phone.locator("#side")).to_be_visible()
    expect(phone.locator("#files-toggle")).to_have_attribute("aria-expanded", "true")
    phone.keyboard.press("Escape")
    expect(phone.locator("#side")).to_be_hidden()


# Check karo ke phone ka Files button files ginta hai.
# Sidebar me ek file upload karo aur band karo; button par "Files · 1" dikhe.
def test_phone_files_button_counts_files(phone):
    mock_upload(phone)
    phone.click("#files-toggle")
    phone.set_input_files("#file-input", TXT)
    phone.click("#upload-btn")
    phone.click("#side-close")
    expect(phone.locator("#files-toggle")).to_contain_text("Files · 1")


# Check karo ke phone par buttons kam az kam 44px ke hain.
# Files toggle, attach, send aur tip ki chaurai/oonchai >= 44px ho, taa ke ungli se dab sakein.
def test_phone_touch_targets_are_at_least_44px(phone):
    phone.click("#files-toggle")
    for sel in ("#side-close", "#files-toggle", "#upload-btn", "#attach-btn", "#send-btn"):
        phone.locator(sel).scroll_into_view_if_needed()
    phone.click("#side-close")
    for sel in ("#files-toggle", "#attach-btn", "#send-btn", ".tip"):
        box = phone.locator(sel).first.bounding_box()
        assert box["width"] >= 44 - 0.5 and box["height"] >= 44 - 0.5, sel


# Check karo ke phone par input text 16px hai taa ke iOS zoom na kare.
# chat-input ka computed font-size "16px" hona chahiye.
def test_phone_composer_text_is_16px_so_ios_does_not_zoom(phone):
    assert phone.evaluate("getComputedStyle(document.getElementById('chat-input')).fontSize") == "16px"


# --- accessibility ----------------------------------------------------------

# Check karo ke har button aur input ka accessible naam hai.
# Har button ka aria-label ya text khali na ho, aur input "Your question" label se mile.
# Screen reader users ke liye yeh zaroori hai.
def test_every_button_and_the_input_has_an_accessible_name(app):
    names = app.evaluate(
        """() => [...document.querySelectorAll('button')].map(b =>
            (b.getAttribute('aria-label') || b.textContent).trim())"""
    )
    assert all(names), names
    expect(app.get_by_label("Your question")).to_be_visible()


# Check karo ke keyboard focus par send button ka focus ring dikhta hai.
# Shift+Tab phir Tab se send par focus laao; outline-style "solid" ho.
def test_keyboard_focus_ring_is_visible_on_send(app):
    app.focus("#send-btn")
    app.keyboard.press("Shift+Tab")
    app.keyboard.press("Tab")
    assert app.evaluate("getComputedStyle(document.activeElement).outlineStyle") == "solid"


# Helper: hex rang (#rrggbb) ki relative luminance WCAG formula se nikalo.
# _ratio isse contrast ratio banata hai.
def _lum(hex_):
    ch = [int(hex_[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    ch = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


# Helper: do hex rangon ka contrast ratio nikalo: (roshan + 0.05) / (gehra + 0.05).
# WCAG contrast test isko 4.5 se compare karta hai.
def _ratio(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# Check karo ke design rang pairs WCAG AA contrast (4.5) poora karte hain.
# Har text/background rang pair ka _ratio 4.5 ya zyada ho, taa ke text aasani se parha jaye.
@pytest.mark.parametrize(
    "fg, bg",
    [
        ("#1a211e", "#ffffff"), ("#5f6563", "#ffffff"), ("#5f6563", "#eef1f0"),
        ("#1d3e56", "#e1f6fd"), ("#0d3d38", "#ccf3ea"), ("#0d3d38", "#b8eae0"),
        ("#582d1d", "#ffefd6"), ("#4f3422", "#fefbe9"), ("#64172b", "#feeaed"),
        ("#193b2d", "#e6f6eb"), ("#4f3422", "#fff7c2"),
        ("#0d3d38", "#e0f8f3"), ("#1a211e", "#f3fbf9"), ("#5f6563", "#e6e9e8"),
    ],
)
def test_design_token_pairs_meet_wcag_aa_contrast(fg, bg):
    assert _ratio(fg, bg) >= 4.5


# --- session persistence (refresh keeps the uploaded files) -------------------

# Helper: browser context ki cookies me se kb_sid cookie nikalo.
# Cookie tests isse value aur flags (httpOnly, sameSite) check karte hain.
def kb_cookie(page):
    return next(c for c in page.context.cookies() if c["name"] == "kb_sid")


# Check karo ke session cookie HttpOnly, Lax hai aur JavaScript ko nahi dikhti.
# document.cookie me kb_sid na ho, taa ke page ka script session na chura sake.
def test_session_cookie_is_httponly_lax_and_invisible_to_scripts(app):
    cookie = kb_cookie(app)
    assert cookie["httpOnly"] and cookie["sameSite"] == "Lax"
    assert "kb_sid" not in app.evaluate("document.cookie")


# Check karo ke refresh ke baad session cookie same rehti hai.
# Reload se pehle aur baad kb_sid ki value barabar ho.
def test_refresh_keeps_the_same_session_cookie(app):
    before = kb_cookie(app)["value"]
    app.reload()
    assert kb_cookie(app)["value"] == before


# Check karo ke refresh par uploaded files sidebar me wapas aati hain.
# Fake scroll notes.txt x2 aur guide.pdf de; reload par 2 rows (naam ke order me),
# "2 passages", koi badge nahi, "2 files" aur "3 passages in all" dikhe.
def test_refresh_restores_uploaded_files_in_the_sidebar(app, app_env, live_url):
    m, _ = app_env
    sources = ["notes.txt", "notes.txt", "guide.pdf"]
    m.qdrant.scroll.return_value = ([SimpleNamespace(payload={"metadata": {"source": s}}) for s in sources], None)
    app.reload()
    rows = app.locator(".file-row")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("guide.pdf")
    expect(rows.nth(1)).to_contain_text("notes.txt")
    expect(rows.nth(1)).to_contain_text("2 passages")
    expect(rows.locator(".badge")).to_have_count(0)
    expect(app.locator("#file-count")).to_have_text("2 files")
    expect(app.locator("#sheet-sub")).to_contain_text("3 passages in all")


# Check karo ke wapas aane wali files sirf isi browser ke session ki hain.
# Reload par scroll filter ka session id note karo; cookies saaf karke reload par id badal jaye
# (32 chars), yani har browser sirf apni files dekhta hai.
def test_restored_files_come_from_this_browsers_own_session(app, app_env, live_url):
    m, _ = app_env
    m.qdrant.scroll.return_value = ([], None)
    app.reload()
    app.wait_for_load_state("networkidle")
    first = m.qdrant.scroll.call_args.kwargs["scroll_filter"].must[0].match.value
    app.context.clear_cookies()
    app.reload()
    app.wait_for_load_state("networkidle")
    second = m.qdrant.scroll.call_args.kwargs["scroll_filter"].must[0].match.value
    assert first != second and len(first) == 32


# Check karo ke khali session refresh ke baad pehli visit wali state dikhata hai.
# Reload par "0 files" aur "Start with a document..." heading dikhe.
def test_empty_session_after_refresh_shows_the_first_visit_state(app):
    app.reload()
    expect(app.locator("#file-count")).to_have_text("0 files")
    expect(app.get_by_role("heading", name="Start with a document, then ask a question.")).to_be_visible()


# Check karo ke files restore fail ho to bhi page theek chalta hai.
# /session/files 500 de; phir bhi "0 files" dikhe aur chat input enabled rahe.
def test_failed_restore_does_not_break_the_page(app):
    app.route("**/session/files", lambda r: r.fulfill(status=500, json={"detail": "qdrant down"}))
    app.reload()
    expect(app.locator("#file-count")).to_have_text("0 files")
    expect(app.locator("#chat-input")).to_be_enabled()


# --- file viewer ------------------------------------------------------------

# Helper: fake Qdrant scroll me diye gaye file naam set karo aur page reload karo.
# Reload par app /session/files se yeh files sidebar me restore karta hai.
def restore_files(app, m, *names):
    m.qdrant.scroll.return_value = ([SimpleNamespace(payload={"metadata": {"source": n}}) for n in names], None)
    app.reload()


# Helper: /session/passages ko fake passages (200) ya error (status) se mock karo.
# seen di ho to request URLs save hoti hain, taa ke test query check kar sake.
def mock_passages(page, passages, status=200, seen=None):
    # Route handler: URL seen me save karo (agar diya ho).
    # Status 200 par passages JSON do, warna "That file is not in this session" detail.
    def handle(route):
        if seen is not None:
            seen.append(route.request.url)
        body = {"source": "notes.txt", "passages": passages} if status == 200 else {"detail": "That file is not in this session"}
        route.fulfill(status=status, json=body)

    page.route("**/session/passages*", handle)


# Check karo ke file click se viewer khulta hai aur passages dikhte hain.
# notes.txt restore karke "Open notes.txt" dabao; dialog me heading, "2 passages" aur dono texts.
def test_clicking_a_file_opens_a_viewer_with_its_passages(app, app_env):
    m, _ = app_env
    mock_passages(app, [{"n": 1, "text": "First passage"}, {"n": 2, "text": "Second passage"}])
    restore_files(app, m, "notes.txt")
    app.get_by_role("button", name="Open notes.txt").click()
    dialog = app.locator("#viewer")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("heading", name="notes.txt")).to_be_visible()
    expect(dialog.locator("#viewer-meta")).to_have_text("2 passages")
    expect(dialog.locator(".passages li")).to_have_text(["1First passage", "2Second passage"])


# Check karo ke viewer click ki hui file ko sahi naam se mangta hai.
# "My Notes (v2).md" jaise naam ke liye URL me source sahi encode ho kar jaye.
def test_viewer_requests_the_clicked_file_by_name(app, app_env):
    m, _ = app_env
    seen = []
    mock_passages(app, [{"n": 1, "text": "x"}], seen=seen)
    restore_files(app, m, "My Notes (v2).md")
    app.get_by_role("button", name="Open My Notes (v2).md").click()
    expect(app.locator(".passages li")).to_have_count(1)
    assert seen[0].endswith("/session/passages?source=My%20Notes%20(v2).md")


# Check karo ke viewer button, Escape aur backdrop se band ho aur focus wapas row par aaye.
# Teeno tareeqon se band karke dekho; aakhir me focus file row par ho (keyboard users ke liye).
def test_viewer_closes_with_button_escape_and_backdrop_and_returns_focus(app, app_env):
    m, _ = app_env
    mock_passages(app, [{"n": 1, "text": "x"}])
    restore_files(app, m, "notes.txt")
    row = app.get_by_role("button", name="Open notes.txt")
    row.click()
    app.click("#viewer-close")
    expect(app.locator("#viewer")).not_to_be_visible()
    row.click()
    app.keyboard.press("Escape")
    expect(app.locator("#viewer")).not_to_be_visible()
    row.click()
    app.mouse.click(5, 5)  # on the backdrop
    expect(app.locator("#viewer")).not_to_be_visible()
    expect(row).to_be_focused()


# Check karo ke file na khule to viewer error dikhata hai.
# /session/passages 404 de to viewer body me "That file is not in this session" dikhe.
def test_viewer_shows_the_error_when_the_file_cannot_be_opened(app, app_env):
    m, _ = app_env
    mock_passages(app, [], status=404)
    restore_files(app, m, "notes.txt")
    app.get_by_role("button", name="Open notes.txt").click()
    expect(app.locator("#viewer-body")).to_have_text("That file is not in this session")


# Check karo ke viewer file text ko text dikhata hai, HTML nahi chalata.
# Passage me <img onerror> aur <b> ho; wo saada text dikhe, koi img/b element na bane
# aur window.__pwned set na ho (XSS se bachao).
def test_viewer_shows_file_text_as_text_never_as_html(app, app_env):
    m, _ = app_env
    mock_passages(app, [{"n": 1, "text": "<img src=x onerror=window.__pwned=1><b>bold</b>"}])
    restore_files(app, m, "notes.txt")
    app.get_by_role("button", name="Open notes.txt").click()
    expect(app.locator(".passages p")).to_have_text("<img src=x onerror=window.__pwned=1><b>bold</b>")
    assert app.evaluate("window.__pwned") is None
    expect(app.locator("#viewer img, #viewer b")).to_have_count(0)


# Check karo ke asli backend se passages viewer me sahi tarteeb me aate hain.
# Pehli scroll call file restore kare, doosri chunks ulte order me de; viewer me earlier, later.
def test_real_backend_passages_roundtrip_in_the_viewer(app, app_env):
    m, _ = app_env
    m.qdrant.scroll.side_effect = [
        ([SimpleNamespace(payload={"metadata": {"source": "notes.txt"}})], None),  # restore
        ([SimpleNamespace(payload={"page_content": "later", "metadata": {"chunk": 1}}),
          SimpleNamespace(payload={"page_content": "earlier", "metadata": {"chunk": 0}})], None),  # viewer
    ]
    app.reload()
    app.get_by_role("button", name="Open notes.txt").click()
    expect(app.locator(".passages p")).to_have_text(["earlier", "later"])


# Check karo ke upload ki hui file ki row se bhi viewer khulta hai.
# Fake upload ke baad "Open notes.txt" dabao; viewer me passage "hello" dikhe.
def test_uploaded_file_row_opens_the_viewer_too(app):
    mock_upload(app)
    mock_passages(app, [{"n": 1, "text": "hello"}])
    app.set_input_files("#file-input", TXT)
    app.click("#upload-btn")
    app.get_by_role("button", name="Open notes.txt").click()
    expect(app.locator(".passages p")).to_have_text("hello")


# Check karo ke phone par viewer screen me fit hota hai.
# Lamba passage kholo; viewer ka box 390x844 screen ke andar ho aur horizontal scroll na ho.
def test_phone_viewer_fits_the_screen(phone, app_env):
    m, _ = app_env
    mock_passages(phone, [{"n": 1, "text": "word " * 200}])
    m.qdrant.scroll.return_value = ([SimpleNamespace(payload={"metadata": {"source": "notes.txt"}})], None)
    phone.reload()
    phone.click("#files-toggle")
    phone.get_by_role("button", name="Open notes.txt").click()
    box = phone.locator("#viewer").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] + box["height"] <= 844
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


# --- chat survives a refresh ------------------------------------------------

# Check karo ke refresh ke baad chat sources ke saath wapas aati hai.
# Ek sawal-jawab ke baad mock hata kar reload; user/bot bubbles aur source chip wapas aayein.
def test_refresh_restores_the_conversation_with_sources(app):
    mock_stream(app, stream_ok("**Answer** one", sources=["a.pdf"]))
    ask(app, "First question")
    expect(app.locator(".bubble.bot strong")).to_have_text("Answer")
    app.unroute("**/api/stream")
    app.reload()
    expect(app.locator(".bubble.user")).to_have_text("First question")
    expect(app.locator(".bubble.bot strong")).to_have_text("Answer")
    expect(app.locator(".source-chip")).to_have_count(1)
    expect(app.locator(".empty-state")).to_have_count(0)


# Check karo ke restore hui chat agle sawal ko pichla context deti hai.
# Reload ke baad naya sawal bhejo; history me pichla sawal, jawab aur naya sawal ho.
def test_restored_chat_gives_follow_up_questions_their_context(app):
    mock_stream(app, stream_ok("Earlier answer"))
    ask(app, "Earlier question")
    expect(app.locator(".bubble.bot")).to_have_text("Earlier answer")
    app.unroute("**/api/stream")
    app.reload()
    expect(app.locator(".bubble.bot")).to_have_text("Earlier answer")
    seen = []
    mock_stream(app, stream_ok("Next"), seen=seen)
    ask(app, "Follow up")
    expect(app.locator(".bubble.bot")).to_have_count(2)
    history = json.loads(seen[0].post_data)["history"]
    assert [h["content"] for h in history] == ["Earlier question", "Earlier answer", "Follow up"]


# Check karo ke restore hone ke baad bhi "don't know" jawab callout hi rehta hai.
# NOT_FOUND jawab ke baad reload; wapas bhi "could not find" callout dikhe.
def test_restored_not_found_answer_is_still_a_callout(app):
    mock_stream(app, sse(("token", {"text": NOT_FOUND}), ("sources", {"sources": []}), ("done", {})))
    ask(app, "Grading?")
    expect(app.locator(".callout")).to_have_count(1)
    app.unroute("**/api/stream")
    app.reload()
    expect(app.locator(".callout")).to_contain_text("I could not find that in your documents")


# Check karo ke doosra session is browser ki chat nahi dekh sakta.
# Chat ke baad cookies saaf karke reload (naya session); koi user bubble na ho, empty state dikhe.
def test_another_session_does_not_see_this_browsers_chat(app):
    mock_stream(app, stream_ok("Private answer"))
    ask(app, "Private question")
    expect(app.locator(".bubble.bot")).to_be_visible()
    app.unroute("**/api/stream")
    app.context.clear_cookies()  # = a different session
    app.reload()
    expect(app.locator(".bubble.user")).to_have_count(0)
    expect(app.locator(".empty-state")).to_have_count(1)


# Check karo ke Clear chat baatcheet khali karta hai aur refresh ke baad bhi khali rehti hai.
# Clear ke baad bubbles 0, empty state wapas, button chhup jaye; reload par bhi koi bubble nahi.
def test_clear_chat_empties_the_conversation_and_it_stays_empty_after_refresh(app):
    mock_stream(app, stream_ok("Answer"))
    ask(app, "Question")
    expect(app.locator("#clear-chat")).to_be_visible()
    app.click("#clear-chat")
    expect(app.locator(".bubble")).to_have_count(0)
    expect(app.locator(".empty-state")).to_have_count(1)
    expect(app.locator("#clear-chat")).to_be_hidden()
    app.reload()
    expect(app.locator(".bubble")).to_have_count(0)


# Check karo ke chat clear karne ke baad bhi example sawal kaam karte hain.
# Clear ke baad pehli tip click karo; input me chapter 3 wala sawal aaye.
def test_example_questions_still_work_after_clearing_the_chat(app):
    mock_stream(app, stream_ok("Answer"))
    ask(app, "Question")
    app.click("#clear-chat")
    app.locator(".tip").first.click()
    expect(app.locator("#chat-input")).to_have_value("What are the main points of chapter 3?")


# Check karo ke kharab saved chat se page nahi tootta.
# localStorage ki "kb-chat:" key me ghalat JSON daal kar reload; input enabled, koi bubble nahi.
def test_corrupt_saved_chat_does_not_break_the_page(app):
    key = app.evaluate("Object.keys(localStorage).find(k => k.startsWith('kb-chat:')) || null")
    if key is None:
        mock_stream(app, stream_ok("x"))
        ask(app, "q")
        expect(app.locator(".bubble.bot")).to_be_visible()
        expect(app.locator("#send-btn")).to_be_enabled()  # chat is saved when the answer is complete
        key = app.evaluate("Object.keys(localStorage).find(k => k.startsWith('kb-chat:'))")
    app.evaluate("k => localStorage.setItem(k, '{not json')", key)
    app.reload()
    expect(app.locator("#chat-input")).to_be_enabled()
    expect(app.locator(".bubble")).to_have_count(0)


# Check karo ke chat sirf aakhri (20 sawal-jawab) messages rakhti hai.
# 25 sawal bhej kar reload; sirf 20 user bubbles bachein aur aakhri "q24" ho.
def test_chat_keeps_only_the_most_recent_messages(app):
    mock_stream(app, stream_ok("A"))
    for i in range(25):
        ask(app, f"q{i}")
        expect(app.locator(".bubble.bot")).to_have_count(i + 1)
        expect(app.locator("#send-btn")).to_be_enabled()
    app.unroute("**/api/stream")
    app.reload()
    expect(app.locator(".bubble.user")).to_have_count(20)  # 40 messages = 20 Q/A pairs
    expect(app.locator(".bubble.user").last).to_have_text("q24")


# --- theme toggle -----------------------------------------------------------

# Check karo ke theme toggle dark/light badalta hai aur choice yaad rakhta hai.
# Light se dark (aria-pressed true), reload ke baad bhi dark, phir click par wapas light.
def test_theme_toggle_switches_and_remembers_the_choice(app):
    expect(app.locator("html")).to_have_attribute("data-theme", "light")
    toggle = app.locator("#theme-toggle")
    expect(toggle).to_have_attribute("aria-pressed", "false")

    toggle.click()
    expect(app.locator("html")).to_have_attribute("data-theme", "dark")
    expect(toggle).to_have_attribute("aria-pressed", "true")

    app.reload()
    expect(app.locator("html")).to_have_attribute("data-theme", "dark")  # choice saved

    app.locator("#theme-toggle").click()
    expect(app.locator("html")).to_have_attribute("data-theme", "light")
