const { contextBridge, ipcRenderer } = require("electron");

// Expose safe APIs to renderer process via contextBridge
contextBridge.exposeInMainWorld("app", {
  /**
   * Check if backend is healthy
   * @returns {Promise<{ok: boolean, status?: number, error?: string}>}
   */
  getBackendStatus: () => ipcRenderer.invoke("app:get-backend-status"),

  /**
   * Open URL in external browser
   * @param {string} url - URL to open
   * @returns {Promise<void>}
   */
  openExternal: (url) => ipcRenderer.invoke("app:open-external", url),
});
