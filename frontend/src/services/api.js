/**
 * API service — opendataloader-pdf backend
 */
import axios from "axios";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8002";

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: { "Content-Type": "multipart/form-data" },
});

/**
 * Upload a single PDF/image.
 * @param {File} file
 * @param {"markdown"|"json"|"html"} outputFormat
 * @param {Function} onProgress
 */
export const uploadPDF = async (file, outputFormat = "markdown", onProgress) => {
  const formData = new FormData();
  formData.append("file", file);
  try {
    const response = await api.post(
      `/api/upload?output_format=${encodeURIComponent(outputFormat)}`,
      formData,
      {
        onUploadProgress: (e) => {
          if (onProgress) onProgress(Math.round((e.loaded * 100) / e.total));
        },
      }
    );
    return response.data;
  } catch (error) {
    throw new Error(
      error.response?.data?.detail ||
        error.response?.data?.error ||
        error.message ||
        "Upload failed"
    );
  }
};

/**
 * Upload multiple PDF/image files for batch OCR.
 * @param {File[]} files
 * @param {"markdown"|"json"|"html"} outputFormat
 * @param {Function} onProgress
 */
export const uploadBatch = async (files, outputFormat = "markdown", onProgress) => {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  try {
    const response = await api.post(
      `/api/upload-batch?output_format=${encodeURIComponent(outputFormat)}`,
      formData,
      {
        timeout: 300_000 + files.length * 120_000, // 5min base + 2min per file
        onUploadProgress: (e) => {
          if (onProgress) onProgress(Math.round((e.loaded * 100) / e.total));
        },
      }
    );
    return response.data;
  } catch (error) {
    throw new Error(
      error.response?.data?.detail ||
        error.response?.data?.error ||
        error.message ||
        "Batch upload failed"
    );
  }
};

/**
 * Extract 'Notes:' section from multiple engineering drawing PDFs.
 */
export const extractNotesBatch = async (files, includeImage = true, onProgress) => {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  try {
    const response = await api.post(
      `/api/extract-notes-batch?include_image=${includeImage}`,
      formData,
      {
        timeout: 300_000 + files.length * 120_000,
        onUploadProgress: (e) => {
          if (onProgress) onProgress(Math.round((e.loaded * 100) / e.total));
        },
      }
    );
    return response.data;
  } catch (error) {
    throw new Error(
      error.response?.data?.detail ||
        error.response?.data?.error ||
        error.message ||
        "Notes extraction failed"
    );
  }
};

export const checkHealth = async () => {
  try {
    const response = await api.get("/api/health");
    return response.data;
  } catch {
    throw new Error("Backend is not responding");
  }
};

export default api;
