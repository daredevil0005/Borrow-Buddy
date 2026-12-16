const initializePasswordToggles = () => {
  document.querySelectorAll(".toggle-password").forEach((button) => {
    button.addEventListener("click", () => {
      const input = document.getElementById(button.dataset.target);
      if (!input) return;
      const showing = input.type === "password";
      input.type = showing ? "text" : "password";
      button.querySelector(".eye-open")?.toggleAttribute("hidden", showing);
      button.querySelector(".eye-closed")?.toggleAttribute("hidden", !showing);
      button.setAttribute("aria-pressed", String(showing));
      const fieldLabel = button.dataset.target.includes("confirm") ? "password confirmation" : "password";
      button.setAttribute("aria-label", `${showing ? "Hide" : "Show"} ${fieldLabel}`);
    });
  });
};

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initializePasswordToggles, { once: true });
} else {
  initializePasswordToggles();
}
