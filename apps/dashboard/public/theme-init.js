try { document.documentElement.dataset.theme = localStorage.getItem("sdlc-theme") === "dark" ? "dark" : "light"; } catch { document.documentElement.dataset.theme = "light"; }
