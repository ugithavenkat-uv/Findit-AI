/* FindIt AI - small progressive-enhancement helpers */
(function () {
  "use strict";

  // Mobile sidebar toggle
  var toggle = document.getElementById("navToggle");
  var sidebar = document.getElementById("sidebar");
  if (toggle && sidebar) {
    toggle.addEventListener("click", function () {
      var open = sidebar.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        sidebar.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  // Disable submit buttons while processing to prevent duplicate submissions (FR-16).
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!(form instanceof HTMLFormElement) || form.dataset.allowResubmit === "true") return;
    if (form.dataset.submitting === "true") {
      e.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    setTimeout(function () {
      var buttons = form.querySelectorAll('button[type="submit"], input[type="submit"]');
      buttons.forEach(function (btn) {
        btn.disabled = true;
        btn.setAttribute("aria-disabled", "true");
      });
    }, 0);
  });

  // Confirmation for important actions
  document.addEventListener("click", function (e) {
    var el = e.target.closest("[data-confirm]");
    if (el && !el.hasAttribute("data-no-disable")) {
      if (!window.confirm(el.getAttribute("data-confirm"))) e.preventDefault();
    }
  });

  // Mark a notification as read via AJAX without reloading
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-mark-read]");
    if (!btn) return;
    e.preventDefault();
    var csrfMeta = document.querySelector('meta[name="csrf-token"]');
    fetch(btn.getAttribute("data-mark-read"), {
      method: "POST",
      headers: {
        "X-Requested-With": "fetch",
        "X-CSRFToken": csrfMeta ? csrfMeta.getAttribute("content") : ""
      },
      credentials: "same-origin"
    }).then(function (resp) {
      if (resp.ok) {
        var item = btn.closest(".notification-item");
        if (item) item.classList.remove("unread");
        var badge = btn.querySelector(".badge-count");
        if (badge) badge.remove();
      }
    }).catch(function () { /* Notification state can also be changed from the page. */ });
  });

  // Clear image preview validation message on new selection
  document.addEventListener("change", function (e) {
    if (e.target && e.target.type === "file") {
      var preview = document.querySelector("[data-file-preview]");
      if (preview && e.target.files && e.target.files[0]) {
        var file = e.target.files[0];
        var valid = ["image/jpeg", "image/png", "image/webp"].indexOf(file.type) !== -1;
        var sizeOk = file.size <= 5 * 1024 * 1024;
        preview.textContent = valid && sizeOk
          ? "Selected: " + file.name + " (" + Math.round(file.size / 1024) + " KB)"
          : "Please choose a JPEG, PNG or WebP image under 5 MB.";
        preview.className = "hint " + (valid && sizeOk ? "" : "field-error");
      }
    }
  });
})();
