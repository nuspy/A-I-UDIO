import { Filesystem, Directory } from "@capacitor/filesystem";

async function urlToBase64(url: string): Promise<string> {
  if (url.startsWith("data:")) return url.split(",")[1] ?? "";
  const res = await fetch(url);
  const blob = await res.blob();
  return await new Promise<string>((resolve, reject) => {
    const r = new FileReader();
    r.onloadend = () => resolve((r.result as string).split(",")[1] ?? "");
    r.onerror = reject;
    r.readAsDataURL(blob);
  });
}

/** Salva un media (immagine/video) nei Documenti del dispositivo. Ritorna l'URI. */
export async function saveMediaToDevice(url: string, kind: "image" | "video"): Promise<string> {
  const data = await urlToBase64(url);
  const ext = kind === "video" ? "mp4" : "jpg";
  const name = `callapicall_${Date.now()}.${ext}`;
  const res = await Filesystem.writeFile({
    path: name,
    data,
    directory: Directory.Documents,
    recursive: true,
  });
  return res.uri;
}
