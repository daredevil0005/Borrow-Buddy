document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".toggle-password").forEach((button) => {
    button.addEventListener("click", () => {
      const input = document.getElementById(button.dataset.target);
      if (!input) return;
      const showing = input.type === "password";
      input.type = showing ? "text" : "password";
      button.textContent = showing ? "Hide" : "Show";
      button.setAttribute("aria-label", `${showing ? "Hide" : "Show"} password`);
    });
  });

  const filters = [...document.querySelectorAll("[data-item-filter]")];
  const availableOnly = document.querySelector("[data-item-available]");
  const cards = [...document.querySelectorAll(".item-result")];
  const empty = document.getElementById("filter-empty");
  if (!cards.length || !filters.length) return;

  const applyFilters = () => {
    let visible = 0;
    cards.forEach((card) => {
      const matchesText = filters.every((field) => {
        const value = field.value.trim().toLowerCase();
        return !value || (card.dataset[field.dataset.itemFilter] || "").includes(value);
      });
      const status = (card.dataset.available || "").toLowerCase();
      const matchesAvailability = !availableOnly?.checked || ["available", "true", "yes"].includes(status);
      const show = matchesText && matchesAvailability;
      card.classList.toggle("d-none", !show);
      if (show) visible += 1;
    });
    empty?.classList.toggle("d-none", visible > 0);
  };

  filters.forEach((field) => field.addEventListener("input", applyFilters));
  availableOnly?.addEventListener("change", applyFilters);
});
