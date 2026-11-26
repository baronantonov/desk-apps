(() => {
  if (typeof window === "undefined") return;
  if (window.DeskApp && window.DeskApp.__initialized) return;

  const DEFAULT_BRIDGE_URL = "http://127.0.0.1:47821";
  let cachedInfo = null;
  let infoPromise = null;

  function getInvoke() {
    if (window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === "function") {
      return window.__TAURI__.core.invoke;
    }
    if (window.__TAURI_INTERNALS__ && typeof window.__TAURI_INTERNALS__.invoke === "function") {
      return window.__TAURI_INTERNALS__.invoke;
    }
    return null;
  }

  function hasTauri() {
    return getInvoke() !== null;
  }

  async function invoke(cmd, args = {}) {
    const fn = getInvoke();
    if (!fn) {
      throw new Error(`DeskApp IPC unavailable outside Tauri runtime (command: ${cmd})`);
    }
    return fn(cmd, args);
  }

  async function info(forceRefresh = false) {
    if (cachedInfo && !forceRefresh) return cachedInfo;
    if (infoPromise && !forceRefresh) return infoPromise;

    infoPromise = (async () => {
      if (!hasTauri()) {
        const fallback = {
          id: "browser-preview",
          name: document.title || "Desk App",
          version: "0.0.0",
          description: "",
          tier: "instant",
          permission_level: "L0",
          permissions: {},
          sidecar_url: null,
          sidecar_token: null,
          bridge_url: DEFAULT_BRIDGE_URL,
          data_dir: null,
          standalone: false,
        };
        cachedInfo = fallback;
        return fallback;
      }
      const data = await invoke("desk_get_app_info");
      cachedInfo = data;
      return data;
    })();

    try {
      return await infoPromise;
    } finally {
      infoPromise = null;
    }
  }

  async function ready() {
    if (document.readyState === "loading") {
      await new Promise((resolve) => {
        document.addEventListener("DOMContentLoaded", resolve, { once: true });
      });
    }
    return info();
  }

  const ai = {
    async chat(messages, options = {}) {
      if (hasTauri()) {
        return invoke("desk_ai_chat", {
          messages,
          options: options || {},
        });
      }

      // Browser-only fallback outside Tauri runtime
      const appInfo = await info();
      const base = (options && options.bridgeUrl) || (appInfo && appInfo.bridge_url) || DEFAULT_BRIDGE_URL;
      const resp = await fetch(`${base.replace(/\/+$/, "")}/v1/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages,
          provider: options && options.provider ? options.provider : undefined,
          model: options && options.model ? options.model : undefined,
          temperature: options && options.temperature !== undefined ? options.temperature : undefined,
          max_tokens: options && options.max_tokens !== undefined ? options.max_tokens : undefined,
          system: options && options.system ? options.system : undefined,
        }),
      });
      if (!resp.ok) {
        const text = await resp.text();
        throw new Error(`AI Bridge error (${resp.status}): ${text}`);
      }
      return resp.json();
    },
  };

  const os = {
    async notify(title, body = "") {
      return invoke("desk_os_notify", { title: String(title ?? ""), body: String(body ?? "") });
    },
    async tray(opts = {}) {
      return invoke("desk_os_tray_update", {
        tooltip: opts.tooltip !== undefined ? String(opts.tooltip) : null,
        title: opts.title !== undefined ? String(opts.title) : null,
      });
    },
    clipboard: {
      async read() {
        return invoke("desk_clipboard_read");
      },
      async write(text) {
        return invoke("desk_clipboard_write", { text: String(text ?? "") });
      },
    },
  };

  const fs = {
    async read(path) {
      return invoke("desk_fs_read", { path: String(path) });
    },
    async write(path, content) {
      return invoke("desk_fs_write", { path: String(path), content: String(content ?? "") });
    },
    async list(path = ".") {
      return invoke("desk_fs_list", { path: path === undefined || path === null ? "." : String(path) });
    },
  };

  const shell = {
    async run(command, args = [], options = {}) {
      return invoke("desk_shell_run", {
        command: String(command),
        args: Array.isArray(args) ? args.map(String) : [],
        options: options || {},
      });
    },
  };

  const win = {
    async setAlwaysOnTop(enabled) {
      return invoke("desk_window_set_always_on_top", { enabled: Boolean(enabled) });
    },
    async setTitle(title) {
      return invoke("desk_window_set_title", { title: String(title ?? "") });
    },
    async show() {
      return invoke("desk_window_show");
    },
    async hide() {
      return invoke("desk_window_hide");
    },
    async minimize() {
      return invoke("desk_window_minimize");
    },
  };

  const sidecar = {
    async url() {
      const appInfo = await info();
      if (!appInfo || !appInfo.sidecar_url) {
        throw new Error("Sidecar is not active for this app");
      }
      return String(appInfo.sidecar_url).replace(/\/+$/, "");
    },
    async fetch(path = "/", init = {}) {
      const appInfo = await info();
      if (!appInfo || !appInfo.sidecar_url) {
        throw new Error("Sidecar is not active for this app");
      }
      const base = String(appInfo.sidecar_url).replace(/\/+$/, "");
      const rel = String(path || "/");
      const normalized = rel.startsWith("/") ? rel : `/${rel}`;
      const nextInit = { ...(init || {}) };
      if (appInfo.sidecar_token) {
        const headers = new Headers(nextInit.headers || undefined);
        if (!headers.has("Authorization")) {
          headers.set("Authorization", `Bearer ${appInfo.sidecar_token}`);
        }
        nextInit.headers = headers;
      }
      return window.fetch(`${base}${normalized}`, nextInit);
    },
  };

  window.DeskApp = {
    __initialized: true,
    version: "1.0.0",
    hasTauri,
    info,
    ready,
    ai,
    os,
    fs,
    shell,
    window: win,
    sidecar,
  };
})();
