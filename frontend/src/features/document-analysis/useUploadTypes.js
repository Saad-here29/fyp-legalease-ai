// Hook: the file types the server can extract text from, and the matching accept string for file inputs.
import { useQuery } from "@tanstack/react-query";
import { documentsApi } from "./api";

// File types this server can extract text from. Images are listed only when
// OCR (Tesseract) is set up on the server; until it says so, assume it isn't.
const BASE_TYPES = ["PDF", "DOCX", "TXT"];
const EXTENSIONS = { PDF: ".pdf", DOCX: ".docx", TXT: ".txt", PNG: ".png", JPG: ".jpg,.jpeg" };

export function useUploadTypes() {
  const { data } = useQuery({
    queryKey: ["upload-capabilities"],
    queryFn: documentsApi.capabilities,
    staleTime: Infinity,
  });
  const types = data?.accepted_types || BASE_TYPES;
  return { types, accept: types.map((t) => EXTENSIONS[t]).join(",") };
}
