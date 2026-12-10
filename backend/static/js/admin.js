(() => {
  const sidebar = document.getElementById("adminSidebar");
  const scrim = document.getElementById("adminScrim");
  const toggle = document.getElementById("sidebarToggle");
  if (!sidebar || !scrim || !toggle) return;
  const shell = document.body;
  const mobile = window.matchMedia("(max-width: 991.98px)");
  if (!mobile.matches && localStorage.getItem("borrowbuddy-admin-collapsed") === "true") {
    shell.classList.add("admin-collapsed");
  }
  const close = () => {
    sidebar.classList.remove("is-open");
    scrim.classList.remove("is-visible");
    toggle.setAttribute("aria-expanded", "false");
  };
  toggle.addEventListener("click", () => {
    if (!mobile.matches) {
      const collapsed = shell.classList.toggle("admin-collapsed");
      localStorage.setItem("borrowbuddy-admin-collapsed", String(collapsed));
      toggle.setAttribute("aria-expanded", String(!collapsed));
      return;
    }
    const open = !sidebar.classList.contains("is-open");
    sidebar.classList.toggle("is-open", open);
    scrim.classList.toggle("is-visible", open);
    toggle.setAttribute("aria-expanded", String(open));
  });
  scrim.addEventListener("click", close);
  mobile.addEventListener("change", () => {
    close();
    if (mobile.matches) shell.classList.remove("admin-collapsed");
  });
  document.addEventListener("keydown", event => { if (event.key === "Escape") close(); });
})();
