// Sending a recording to somebody (messenger, mail — whatever the phone's
// share sheet offers) or keeping it on the phone.

export function saveAudioFile(url, filename) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function fetchAudioFile(url, filename) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error("fetch failed");
  const blob = await resp.blob();
  return new File([blob], filename, { type: blob.type || "audio/wav" });
}

// Starts loading the file now, so that the share sheet can open right on the
// tap: phones only allow it straight after a tap, and waiting for a download
// first can make them refuse.
export function prepareAudioShare(url, filename) {
  if (!(navigator.canShare && navigator.share)) return null;
  const promise = fetchAudioFile(url, filename);
  promise.catch(() => {});
  return promise;
}

// Opens the share sheet with the audio file. Where the browser cannot share
// files (a computer, an old phone) the file is saved instead.
export async function shareAudioFile(url, filename, prepared, text) {
  try {
    const file = await (prepared || fetchAudioFile(url, filename));
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      const data = { files: [file], title: "Запись из PLYNGER" };
      if (text) data.text = text;
      await navigator.share(data);
      return;
    }
  } catch (e) {
    if (e && e.name === "AbortError") return; // closed the share sheet
  }
  saveAudioFile(url, filename);
}

// Sends several recordings at once, [{ url, filename }]. Where the browser
// cannot share files, they are saved one after another instead.
export async function shareAllAudioFiles(items, text) {
  if (items.length === 0) return;
  if (items.length === 1) return shareAudioFile(items[0].url, items[0].filename, null, text);
  try {
    const files = await Promise.all(items.map((it) => fetchAudioFile(it.url, it.filename)));
    if (navigator.canShare && navigator.canShare({ files })) {
      const data = { files, title: "Записи из PLYNGER" };
      if (text) data.text = text;
      await navigator.share(data);
      return;
    }
  } catch (e) {
    if (e && e.name === "AbortError") return;
  }
  items.forEach((it, i) => setTimeout(() => saveAudioFile(it.url, it.filename), i * 400));
}
