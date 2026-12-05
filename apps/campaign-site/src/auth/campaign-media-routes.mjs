const id = "[0-9A-HJKMNP-TV-Z]{26}";
export const campaignMediaKey =
  /^campaigns\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(png|jpg|webp)$/;
export function campaignMediaFileKey(path) {
  const prefix = "/_emdash/api/media/file/";
  if (!path.startsWith(prefix)) return null;
  const raw = path.slice(prefix.length);
  if (campaignMediaKey.test(raw)) return raw;
  try {
    const decoded = decodeURIComponent(raw);
    // Exactly one canonical encodeURIComponent representation is admitted.
    // Mixed/lowercase/double encodings and traversal are not alternative keys.
    return campaignMediaKey.test(decoded) && encodeURIComponent(decoded) === raw
      ? decoded
      : null;
  } catch {
    return null;
  }
}
// The editor's preview URL of a private file carries the content hash as a
// cache key (`?_emdash_media=<sha256>`, upstream getMediaPreviewUrl). It
// selects nothing; any other query on a single-media route is refused.
export function campaignMediaQueryAllowed(route, searchParams) {
  const keys = [...searchParams.keys()];
  if (!keys.length) return true;
  return (
    route === "file" &&
    keys.length === 1 &&
    keys[0] === "_emdash_media" &&
    /^[0-9a-f]{64}$/.test(searchParams.get("_emdash_media") ?? "")
  );
}
export function campaignMediaRoute(path, method) {
  if (path === "/_emdash/api/media" && method === "GET") return "list";
  if (path === "/_emdash/api/media/upload-url" && method === "POST")
    return "reserve";
  if (new RegExp(`^/_emdash/api/media/${id}$`).test(path) && method === "GET")
    return "get";
  // The editor's "Edit asset" dialog saves the alt text here.
  if (new RegExp(`^/_emdash/api/media/${id}$`).test(path) && method === "PUT")
    return "update";
  if (
    new RegExp(`^/_emdash/api/media/${id}/upload$`).test(path) &&
    method === "PUT"
  )
    return "upload";
  if (
    new RegExp(`^/_emdash/api/media/${id}/confirm$`).test(path) &&
    method === "POST"
  )
    return "confirm";
  if (method === "GET" && campaignMediaFileKey(path) !== null) return "file";
  return null;
}
