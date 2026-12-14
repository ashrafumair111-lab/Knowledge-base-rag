const chat = document.getElementById("chat");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");
const sendBtn = document.getElementById("send-btn");
const attachBtn = document.getElementById("attach-btn");

const history = []; // chat context - follow-ups backend ko bhejne ke liye

const fileInput = document.getElementById("file-input");
const fileLabelText = document.getElementById("file-label-text");
const fileClear = document.getElementById("file-clear");
const uploadBtn = document.getElementById("upload-btn");
const uploadStatus = document.getElementById("upload-status");
const dropzone = document.getElementById("dropzone");

const side = document.getElementById("side");
const filesToggle = document.getElementById("files-toggle");
const sideClose = document.getElementById("side-close");
const fileList = document.getElementById("file-list");
const fileEmpty = document.getElementById("file-empty");
const fileCount = document.getElementById("file-count");
const filesTopCount = document.getElementById("files-top-count");
const sheetSub = document.getElementById("sheet-sub");
const clearChatBtn = document.getElementById("clear-chat");
const viewer = document.getElementById("viewer");
const viewerTitle = document.getElementById("viewer-title");
const viewerMeta = document.getElementById("viewer-meta");
const viewerBody = document.getElementById("viewer-body");
const emptyStateTemplate = chat.querySelector(".empty-state").cloneNode(true);

// ---------- theme (light / dark) ----------

const themeToggle = document.getElementById("theme-toggle");
const THEME_KEY = "kb-theme";

// abhi page par kaunsi theme lagi hai (dark ya light) - wahi batata hai
// <html> ke data-theme se padhta hai; dark ke ilawa sab kuch 'light' maana jata hai
function currentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

// theme page par lagao aur toggle button ka aria-label/title us ke mutabiq badlo
// aria-pressed se screen reader ko pata chalta hai ke dark mode on hai ya off
function applyTheme(theme) {
  const dark = theme === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  themeToggle.setAttribute("aria-pressed", String(dark));
  const label = dark ? "Switch to light mode" : "Switch to dark mode";
  themeToggle.setAttribute("aria-label", label);
  themeToggle.title = label;
}

applyTheme(currentTheme()); // head script ne paint se pehle theme laga di thi

// toggle click: theme ulti karo, choice localStorage me yaad rakho (blocked ho to bhi chale)
// saved theme agli baar page load par head script paint se pehle laga deti hai
themeToggle.addEventListener("click", () => {
  const next = currentTheme() === "dark" ? "light" : "dark";
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch (err) {}
  applyTheme(next);
});

// Jab tak user khud choose na kare, OS ki setting follow karo.
// localStorage me choice ho (ya storage blocked ho) to kuch nahi; warna OS wali theme lagao
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  try {
    if (localStorage.getItem(THEME_KEY)) return; // user ki choice jeetati hai
  } catch (err) {
    return;
  }
  applyTheme(e.matches ? "dark" : "light");
});

// Session ab server ka signed HttpOnly cookie (kb_sid) hai - same-origin fetch use khud bhejta hai.
// Refresh par wahi session milta hai, isliye uploaded files wapas aati hain (restoreFiles).

// Backend ka "answer nahi mila" jumla (main.py prompt) - isse yellow callout dikhta hai
const NOT_FOUND_TEXT = "I don't know from uploaded PDF.";
const NOT_FOUND_COPY =
  "I could not find that in your documents. Try adding another file, or ask about something the files cover.";

const SVG = {
  info:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4.5M12 16h.01"/></svg>',
  doc:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
};

// ---------- messages ----------

// kya jawab backend ka "answer nahi mila" jumla hai? (aakhri dot/space aur case ignore)
// jawab poora aane ke baad check hota hai; true ho to bubble ki jagah yellow callout dikhta hai
function isNotFound(text) {
  return text.trim().replace(/[.\s]+$/, "").toLowerCase() === NOT_FOUND_TEXT.slice(0, -1).toLowerCase();
}

// Streaming ke dauran jawab "I don't know..." ka shuruaati hissa ho to card hold karte hain,
// taaki callout ki jagah pehle ek jhalak card na dikhe.
// true tab tak rehta hai jab tak ab tak aaya text us jumle ki shuruaat se milta ho
function mightBeNotFound(text) {
  return NOT_FOUND_TEXT.toLowerCase().startsWith(text.trim().toLowerCase());
}

// Bot answers are Markdown. marked does not sanitize, so DOMPurify (tag/attr allow-list) cleans
// its HTML before it touches the DOM; links are forced to open safely in a new tab.
const MD_TAGS = [
  "p", "br", "strong", "em", "del", "code", "pre", "blockquote", "hr", "a",
  "ul", "ol", "li", "h1", "h2", "h3", "h4", "table", "thead", "tbody", "tr", "th", "td",
];
// sanitize ke baad har link ko naye tab me safely kholo (noopener noreferrer)
// noopener se naya tab window.opener ke zariye hamare page ko chhed nahi sakta
DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

// Markdown ko HTML banao, DOMPurify se saaf karo, phir element me daalo
// marked GFM + line breaks ke saath; sirf MD_TAGS aur href/title bachte hain, baaki hat jata hai
function renderMarkdown(el, text) {
  el.innerHTML = DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: true }), {
    ALLOWED_TAGS: MD_TAGS,
    ALLOWED_ATTR: ["href", "title"],
  });
}

// chat me callout box dikhao ("nahi mila" ya error wala) aur us ki row return karo
// kind "error" ho to laal style; text textContent se jata hai, isliye HTML nahi banta
function addCallout(text, kind) {
  removeEmptyState();
  const row = document.createElement("div");
  row.className = `msg-row ${kind}`;
  const box = document.createElement("div");
  box.className = `callout ${kind === "error" ? "error" : ""}`;
  box.innerHTML = SVG.info;
  const body = document.createElement("div");
  body.className = "callout-text";
  body.textContent = text;
  box.appendChild(body);
  row.appendChild(box);
  chat.appendChild(row);
  chat.scrollTop = chat.scrollHeight;
  return row;
}

// pehla message aate hi chat ki khali-state (welcome wala hissa) hata do
// clear chat par ye hissa emptyStateTemplate se wapas aa jata hai
function removeEmptyState() {
  const empty = chat.querySelector(".empty-state");
  if (empty) empty.remove();
}

// chat me message bubble banao: user ka text, bot ka Markdown, ya typing dots
// cls "error" ho to callout banta hai; row return hoti hai taake baad me sources/update jod saken
function addMessage(text, cls) {
  if (cls === "error") return addCallout(text, "error");
  removeEmptyState();

  const row = document.createElement("div");
  row.className = `msg-row ${cls}`;

  const col = document.createElement("div");
  col.className = "msg-col";

  const bubble = document.createElement("div");
  bubble.className = `bubble ${cls}`;

  if (cls.includes("typing")) {
    bubble.setAttribute("aria-label", "Thinking");
    bubble.innerHTML = '<span class="tdot"></span><span class="tdot"></span><span class="tdot"></span>';
  } else if (cls === "bot") {
    bubble.classList.add("md");
    renderMarkdown(bubble, text);
  } else {
    bubble.textContent = text;
  }
  col.appendChild(bubble);

  row.appendChild(col);
  chat.appendChild(row);
  chat.scrollTop = chat.scrollHeight;
  return row;
}

// bot ke jawab ke neeche "From" chips dikhao - jawab kin files se aaya
// row na ho ya sources khali hon to kuch nahi; chips .msg-col ke andar lagti hain
function addSources(row, sources) {
  if (!row || !Array.isArray(sources) || !sources.length) return;
  const wrap = document.createElement("div");
  wrap.className = "sources";
  const label = document.createElement("span");
  label.textContent = "From";
  wrap.appendChild(label);
  // har source file ke liye icon wala ek chip banao
  // naam textContent se lagta hai, taake file ka naam HTML ban kar na chale
  sources.forEach((name) => {
    const chip = document.createElement("span");
    chip.className = "source-chip";
    chip.innerHTML = SVG.doc;
    const text = document.createElement("span");
    text.textContent = name;
    chip.appendChild(text);
    wrap.appendChild(chip);
  });
  row.querySelector(".msg-col").appendChild(wrap);
  chat.scrollTop = chat.scrollHeight;
}

// ---------- files in this session (sidebar) ----------

const sessionFiles = new Map(); // name -> { chunks, status }

const STATUS_BADGE = {
  ingested: ["Added", "added"],
  overwritten: ["Updated", "updated"],
  skipped: ["Already added", "dup"],
};

// file extension se sidebar ka type label aur CSS class nikalo
// pdf -> PDF, txt -> TXT, baaki sab (md/markdown) -> MD
function fileKind(name) {
  const ext = name.split(".").pop().toLowerCase();
  if (ext === "pdf") return ["PDF", "pdf"];
  if (ext === "txt") return ["TXT", "txt"];
  return ["MD", "md"];
}

// ginti ke saath sahi English lafz: 1 file, 2 files
// sidebar, viewer aur upload status sab isi se text banate hain
function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

// sidebar ki file list dobara banao, counts/subtitle update karo; latest file highlight hoti hai
// purani rows hata kar sessionFiles Map se nayi banti hain; latest = abhi upload hui file
function renderFiles(latest) {
  fileList.querySelectorAll(".file-row").forEach((el) => el.remove());
  // har file ke liye ek clickable row banao: type, naam, passages aur badge
  // row click par openViewer khulta hai; refresh ke baad wapas aayi files par badge nahi hota
  sessionFiles.forEach((info, name) => {
    const [label, kind] = fileKind(name);
    const badgeInfo = STATUS_BADGE[info.status]; // restored files (after refresh) have no badge

    const row = document.createElement("button");
    row.type = "button";
    row.className = `file-row${name === latest ? " latest" : ""}`;
    row.setAttribute("aria-label", `Open ${name}`);
    row.addEventListener("click", () => openViewer(name));

    const type = document.createElement("span");
    type.className = `file-type ${kind}`;
    type.textContent = label;

    const infoEl = document.createElement("div");
    infoEl.className = "file-info";
    const nameEl = document.createElement("div");
    nameEl.className = "file-name";
    nameEl.textContent = name;
    nameEl.title = name;
    const meta = document.createElement("div");
    meta.className = "file-meta";
    const passages = document.createElement("span");
    passages.textContent = plural(info.chunks, "passage");
    meta.append(passages);
    if (badgeInfo) {
      const badge = document.createElement("span");
      badge.className = `badge ${badgeInfo[1]}`;
      badge.textContent = badgeInfo[0];
      meta.append(badge);
    }
    infoEl.append(nameEl, meta);

    row.append(type, infoEl);
    fileList.appendChild(row);
  });

  const files = sessionFiles.size;
  const passages = [...sessionFiles.values()].reduce((sum, f) => sum + f.chunks, 0);
  fileEmpty.hidden = files > 0;
  fileCount.textContent = plural(files, "file");
  filesTopCount.textContent = files;
  sheetSub.textContent = files
    ? `Ask about the ${plural(files, "file")} in this session, ${plural(passages, "passage")} in all.`
    : "Add a file first, then ask about it in plain words.";
}

// ---------- file viewer ----------

let viewerRequest = 0; // purana jawab naye click ko overwrite na kare

// file ke passages server se la kar viewer dialog me dikhao
// viewerRequest counter: jaldi jaldi clicks par sirf aakhri click ka jawab dikhta hai
// server error ka message viewer ke andar hi dikhta hai
async function openViewer(name) {
  const mine = ++viewerRequest;
  viewerTitle.textContent = name;
  viewerMeta.textContent = "";
  viewerBody.textContent = "Loading\u2026";
  if (!viewer.open) viewer.showModal();
  try {
    const res = await fetch(`/session/passages?source=${encodeURIComponent(name)}`);
    const data = await res.json();
    if (mine !== viewerRequest) return;
    if (!res.ok) throw new Error(data.detail || "Could not open this file");
    viewerMeta.textContent = plural(data.passages.length, "passage");
    const list = document.createElement("ol");
    list.className = "passages";
    // har passage ko number ke saath ek list item banao
    // text textContent se jata hai - file ka content kabhi HTML/script nahi banta
    data.passages.forEach((p) => {
      const item = document.createElement("li");
      const num = document.createElement("span");
      num.className = "passage-n";
      num.textContent = p.n;
      const text = document.createElement("p");
      text.textContent = p.text; // textContent: file ka text kabhi HTML nahi banta
      item.append(num, text);
      list.appendChild(item);
    });
    viewerBody.replaceChildren(list);
  } catch (err) {
    if (mine === viewerRequest) viewerBody.textContent = err.message;
  }
}

document.getElementById("viewer-close").addEventListener("click", () => viewer.close());
// dialog ke bahar (backdrop) click ho to viewer band karo
// andar click par e.target koi andar ka element hota hai, isliye viewer khula rehta hai
viewer.addEventListener("click", (e) => {
  if (e.target === viewer) viewer.close(); // backdrop click
});

// ---------- chat that survives a refresh ----------
// Chat browser me (localStorage) rehti hai, session ke hash wali key par: files server par hain,
// chat sirf is browser ki hai. Key tab milti hai jab /session/files jawab de.

const CHAT_KEEP = 40; // itne aakhri messages
const CHAT_ROLES = ["user", "bot", "notfound"];
const transcript = []; // { role, text, sources? }
let chatKey = null;

// chat localStorage me save karo (sirf aakhri CHAT_KEEP messages); khali ho to key mita do
// Clear button sirf messages hon tab dikhta hai; chatKey abhi na mili ho to save nahi hota
function saveChat() {
  clearChatBtn.hidden = !transcript.length;
  if (!chatKey) return;
  try {
    if (transcript.length) localStorage.setItem(chatKey, JSON.stringify(transcript.slice(-CHAT_KEEP)));
    else localStorage.removeItem(chatKey);
  } catch (err) {
    /* storage full / blocked: chat bas is baar refresh par nahi bachegi */
  }
}

// localStorage se purani chat padho; sirf sahi shakal wale messages rakho
// JSON kharab ho to khali list; galat role ya text wale messages chhod diye jate hain
function loadChat() {
  try {
    const list = JSON.parse(localStorage.getItem(chatKey) || "[]");
    return Array.isArray(list)
      ? list.filter((m) => m && CHAT_ROLES.includes(m.role) && typeof m.text === "string")
      : [];
  } catch (err) {
    return []; // kharab JSON: khali chat se shuru
  }
}

// ek saved message chat me dikhao aur transcript/history me bhi daalo
// role ke hisaab se user bubble, "nahi mila" callout, ya bot jawab + sources banta hai
function showEntry(entry) {
  transcript.push(entry);
  if (entry.role === "user") {
    addMessage(entry.text, "user");
    history.push({ role: "user", content: entry.text });
  } else if (entry.role === "notfound") {
    addCallout(NOT_FOUND_COPY, "notfound");
    history.push({ role: "assistant", content: NOT_FOUND_TEXT });
  } else {
    addSources(addMessage(entry.text, "bot"), Array.isArray(entry.sources) ? entry.sources : []);
    history.push({ role: "assistant", content: entry.text });
  }
}

// "clear chat": screen, history aur saved copy sab saaf karo
// welcome hissa template se wapas aata hai; files server par rehti hain, sirf chat mitti hai
clearChatBtn.addEventListener("click", () => {
  transcript.length = 0;
  history.length = 0;
  chat.replaceChildren(emptyStateTemplate.cloneNode(true));
  saveChat();
  chatInput.focus();
});

// Refresh ke baad is session ki purani files wapas dikhao (server cookie se session pehchanta hai).
// Fail ho to chupchap khali list - app phir bhi naye uploads ke saath chalti hai.
// chat ki localStorage key bhi yahin server ke session hash se banti hai, phir chat load hoti hai
async function restoreFiles() {
  try {
    const res = await fetch("/session/files");
    if (!res.ok) return;
    const { files, session } = await res.json();
    files.forEach((f) => sessionFiles.set(f.source, { chunks: f.chunks, status: "restored" }));
    if (files.length) renderFiles(null);
    chatKey = `kb-chat:${session}`;
    if (transcript.length) saveChat(); // user ne restore se pehle hi likh diya
    else loadChat().forEach(showEntry);
    clearChatBtn.hidden = !transcript.length;
  } catch (err) {
    /* offline / backend down: nothing to restore */
  }
}

// ---------- phone: files sheet ----------

// phone par files sheet kholo/band karo aur focus sahi button par le jao
// body par "side-open" class lagti hai; aria-expanded screen reader ko haalat batata hai
function setSideOpen(open) {
  document.body.classList.toggle("side-open", open);
  filesToggle.setAttribute("aria-expanded", String(open));
  (open ? sideClose : filesToggle).focus();
}

// kya files sidebar abhi screen par dikh raha hai? (phone par chupa hota hai)
// upload error chat me bhi dikhana hai ya nahi, ye isi se tay hota hai
function sideVisible() {
  return getComputedStyle(side).display !== "none";
}

filesToggle.addEventListener("click", () => setSideOpen(true));
sideClose.addEventListener("click", () => setSideOpen(false));
// Escape dabane par khuli files sheet band karo
// sheet band ho to Escape ka koi asar nahi hota
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("side-open")) setSideOpen(false);
});

// ---------- upload ----------

// upload status ka text aur style (busy/ok/warn/err) set karo
// "show" class se status nazar aata hai; cls na ho to sirf saada text
function setUploadStatus(text, cls) {
  uploadStatus.textContent = text;
  uploadStatus.className = `upload-status show ${cls || ""}`;
}

// file chunne ya hatane par label, Upload aur cross button update karo; purana status saaf
// file null ho to Upload button band aur label wapas "Choose file…"
function onFileSelected(file) {
  uploadBtn.disabled = !file;
  fileLabelText.textContent = file ? file.name : "Choose file…";
  fileClear.hidden = !file;
  uploadStatus.className = "upload-status";
  uploadStatus.textContent = "";
}

const BIG_FILE_BYTES = 4 * 1024 * 1024; // 4 MB se bada -> S3 direct (sirf deployed app par)

// badi file: presigned URL se seedha S3 par bhejo, phir server se ingest karwao
// presign fail ho (local dev) to null - caller seedha /upload try karta hai
// S3 PUT ya ingest fail ho to error throw hota hai
async function ingestViaS3(file) {
  const pre = await fetch("/presign", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename: file.name, size: file.size }),
  });
  if (!pre.ok) return null; // S3 available nahi (local dev) -> caller multipart try kare
  const preData = await pre.json();
  const put = await fetch(preData.upload_url, { method: "PUT", body: file });
  if (!put.ok) throw new Error("S3 upload failed (HTTP " + put.status + ")");
  setUploadStatus("Processing…", "busy");
  const res = await fetch("/upload-s3", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ key: preData.key }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Ingest failed");
  return data;
}

// file upload karo (badi ho to pehle S3, warna /upload), phir status aur sidebar update karo
// S3 raasta fail ho to seedha /upload; upload ke dauran Upload button band rehta hai
// error status me dikhta hai, aur phone par sheet band ho to chat me bhi
async function uploadFile(file) {
  uploadBtn.disabled = true;
  try {
    let data = null;
    if (file.size > BIG_FILE_BYTES) {
      setUploadStatus("Uploading directly to S3…", "busy");
      try {
        data = await ingestViaS3(file);
      } catch (err) {
        setUploadStatus("S3 failed, trying direct…", "busy");
      }
    }
    if (!data) {
      setUploadStatus("Uploading…", "busy");
      const form = new FormData();
      form.append("file", file);
      const res = await fetch("/upload", {
        method: "POST",
        body: form,
      });
      data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Upload failed");
    }

    const labels = {
      ingested: ["Added", "ok"],
      overwritten: ["Updated", "ok"],
      skipped: ["Already added — no changes", "warn"],
    };
    const [label, cls] = labels[data.status] || [data.status, ""];

    setUploadStatus(`${label} · ${plural(data.chunks, "passage")}`, cls);
    sessionFiles.set(data.source, { chunks: data.chunks, status: data.status });
    renderFiles(data.source);
  } catch (err) {
    setUploadStatus(err.message, "err");
    // Files sheet band ho (phone) to error chat me bhi dikhao, warna user ko dikhega nahi
    if (!sideVisible()) addMessage(err.message, "error");
  } finally {
    uploadBtn.disabled = false;
  }
}

let uploadOnPick = false; // "+" button se chuni file turant upload hoti hai

// file chuni gayi: label update karo; "+" button se aayi ho to turant upload karo
// uploadOnPick har baar false ho jata hai, taake agli pick sirf label badle
fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  onFileSelected(file);
  if (file && uploadOnPick) uploadFile(file);
  uploadOnPick = false;
});
// Upload button: chuni hui file upload karo
// koi file chuni na ho to kuch nahi hota
uploadBtn.addEventListener("click", () => {
  const file = fileInput.files[0];
  if (file) uploadFile(file);
});
// "+" button: file picker kholo; jo file chuni jaye woh khud upload hogi
// value khali karne se wahi file dobara chunne par bhi "change" event aata hai
attachBtn.addEventListener("click", () => {
  uploadOnPick = true;
  fileInput.value = "";
  fileInput.click();
});

// cross button: clear the selected file -> label shows "Choose file…" again
// cross button: chuni hui file hata do
// onFileSelected(null) se label reset aur Upload button band ho jata hai
fileClear.addEventListener("click", () => {
  fileInput.value = "";
  onFileSelected(null);
});

// drag & drop
// file upar laate waqt dropzone highlight karo (browser ka default kaam roko)
// preventDefault ke bina browser drop par file khud khol deta hai aur drop event nahi aata
["dragenter", "dragover"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  })
);
// file bahar le jane par highlight hata do
// "dragover" class hatne se dropzone wapas normal dikhta hai
["dragleave", "dragend"].forEach((ev) =>
  dropzone.addEventListener(ev, () => dropzone.classList.remove("dragover"))
);
// file drop hone par use file input me daalo aur turant upload karo
// DataTransfer se file input ko bhi wahi file milti hai, taake label aur Upload button sahi rahein
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  const file = e.dataTransfer.files[0];
  if (!file) return;
  const dt = new DataTransfer();
  dt.items.add(file);
  fileInput.files = dt.files;
  onFileSelected(file);
  uploadFile(file);
});

// ---------- chat ----------

// POST /api/stream -> SSE. EventSource sirf GET karta hai, isliye fetch + reader se padho.
// Khali line par block alag: token -> onToken(text), sources yaad, error -> throw; { sources } do.
// Stream na mile (bura status/type) to noStream error - caller tab plain /api use karta hai.
async function streamAnswer(payload, onToken) {
  const res = await fetch("/api/stream", payload);
  const type = res.headers.get("content-type") || "";
  if (!res.ok || !res.body || !type.includes("text/event-stream")) {
    const err = new Error("Streaming not available");
    err.noStream = true; // old/buffering deployment -> caller plain /api try karega
    throw err;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sources = [];

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      let data = "";
      // SSE block ki har line se event ka naam aur data nikalo
      // "event: " aur "data: " prefix kaat kar baaki value lete hain
      block.split("\n").forEach((line) => {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      });
      const parsed = data ? JSON.parse(data) : {};
      if (event === "token") onToken(parsed.text);
      else if (event === "sources") sources = parsed.sources || [];
      else if (event === "error") throw new Error(parsed.detail || "Request failed");
    }
  }
  return { sources };
}

// streaming na chale to purana /api: poora jawab ek saath JSON me aata hai
// error status par server ka detail throw hota hai; warna { content, sources } wapas
async function plainAnswer(payload) {
  const res = await fetch("/api", payload);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Request failed");
  return data;
}

// textarea ki height text ke hisaab se badhao (max 160px)
// pehle height "auto" karte hain taake text mitne par box chhota bhi ho sake
function autosize() {
  chatInput.style.height = "auto";
  chatInput.style.height = Math.min(chatInput.scrollHeight, 160) + "px";
}

chatInput.addEventListener("input", autosize);
// chat box ki keys: requestSubmit wahi submit handler chalata hai jo Send button chalata hai
chatInput.addEventListener("keydown", (e) => {
  // Enter = send, Shift+Enter = new line (IME composition ko mat todo)
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    chatForm.requestSubmit();
  }
});

// example questions: input bharo, bhejo nahi
// event delegation: poori chat par ek listener; click .tip par na ho to kuch nahi
chat.addEventListener("click", (e) => {
  const tip = e.target.closest(".tip");
  if (!tip) return;
  chatInput.value = tip.textContent;
  autosize();
  chatInput.focus();
});

// sawal bhejo: stream se jawab dikhao, fail ho to plain /api; aakhir me chat save karo
// history ke aakhri 12 messages saath jate hain; jawab aane tak Send button band rehta hai
// "nahi mila" jawab callout banta hai, khali jawab error
chatForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (sendBtn.disabled) return;

  const question = chatInput.value.trim();
  if (!question) return;

  addMessage(question, "user");
  history.push({ role: "user", content: question });
  transcript.push({ role: "user", text: question });
  chatInput.value = "";
  autosize();

  sendBtn.disabled = true;
  let typing = addMessage("", "bot typing");

  const payload = {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ input: question, history: history.slice(-12) }),
  };

  let text = "";
  let card = null; // bot row, pehla visible token aane par banta hai

  // har naya token jodo aur bot card update karo; "nahi mila" lagne tak card mat banao
  // pehla dikhne wala token typing dots hata kar card banata hai, phir har token par Markdown dobara
  const onToken = (piece) => {
    text += piece;
    if (!card && mightBeNotFound(text)) return;
    if (!card) {
      typing.remove();
      typing = null;
      card = addMessage(text, "bot");
    } else {
      renderMarkdown(card.querySelector(".bubble"), text);
      chat.scrollTop = chat.scrollHeight;
    }
  };

  try {
    let sources;
    try {
      ({ sources } = await streamAnswer(payload, onToken));
    } catch (err) {
      // Stream shuru hi nahi hui -> wahi sawal purane /api se (kuch dikha nahi, to safe)
      if (!err.noStream || text) throw err;
      const data = await plainAnswer(payload);
      text = data.content;
      sources = data.sources;
    }

    if (typing) typing.remove();
    if (isNotFound(text)) {
      if (card) card.remove();
      addCallout(NOT_FOUND_COPY, "notfound");
      transcript.push({ role: "notfound", text });
    } else if (!text.trim()) {
      throw new Error("The model returned an empty answer.");
    } else {
      if (!card) card = addMessage(text, "bot");
      addSources(card, sources);
      transcript.push({ role: "bot", text, sources: sources || [] });
    }
    history.push({ role: "assistant", content: text });
  } catch (err) {
    if (typing) typing.remove();
    addMessage(err.message, "error");
  } finally {
    saveChat();
    sendBtn.disabled = false;
    chatInput.focus();
  }
});

restoreFiles();
