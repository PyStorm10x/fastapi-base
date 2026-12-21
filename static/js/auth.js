/* Общие хелперы страниц входа/регистрации: тема, пароль, ошибки, busy. */
(function () {
  "use strict";

  var THEME_KEY = "portal_theme";

  var SUN_SVG =
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">' +
    '<circle cx="12" cy="12" r="4"></circle>' +
    '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41' +
    'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"></path>' +
    "</svg>";
  var MOON_SVG =
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path>' +
    "</svg>";

  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light"
      ? "light"
      : "dark";
  }

  function applyTheme(theme) {
    var next = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (e) {
      /* localStorage может быть недоступен */
    }
    var buttons = document.querySelectorAll("[data-theme-toggle]");
    for (var i = 0; i < buttons.length; i += 1) {
      buttons[i].innerHTML = next === "dark" ? SUN_SVG : MOON_SVG;
      buttons[i].setAttribute(
        "aria-label",
        next === "dark" ? "Светлая тема" : "Тёмная тема"
      );
    }
  }

  function toggleTheme() {
    applyTheme(currentTheme() === "dark" ? "light" : "dark");
  }

  function setBusy(button, busy, busyText) {
    if (!button) return;
    button.disabled = !!busy;
    if (busy) {
      button.setAttribute("aria-busy", "true");
    } else {
      button.removeAttribute("aria-busy");
    }
    var label = button.querySelector(".btn-label");
    if (!label) return;
    if (busy) {
      button.dataset.originalLabel = label.textContent;
      if (busyText) label.textContent = busyText;
    } else if (button.dataset.originalLabel) {
      label.textContent = button.dataset.originalLabel;
    }
  }

  function showError(element, message) {
    if (!element) return;
    element.textContent = message;
    element.classList.add("is-visible");
  }

  function clearError(element) {
    if (!element) return;
    element.textContent = "";
    element.classList.remove("is-visible");
  }

  function init() {
    applyTheme(currentTheme());
    var themeButtons = document.querySelectorAll("[data-theme-toggle]");
    for (var i = 0; i < themeButtons.length; i += 1) {
      themeButtons[i].addEventListener("click", toggleTheme);
    }
    var toggles = document.querySelectorAll("[data-toggle-password]");
    for (var j = 0; j < toggles.length; j += 1) {
      toggles[j].addEventListener("click", function (event) {
        var button = event.currentTarget;
        var input = document.getElementById(
          button.getAttribute("data-toggle-password")
        );
        if (!input) return;
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        button.setAttribute("aria-label", show ? "Скрыть пароль" : "Показать пароль");
      });
    }
  }

  window.PortalTheme = { get: currentTheme, set: applyTheme, toggle: toggleTheme };
  window.AuthUI = {
    setBusy: setBusy,
    showError: showError,
    clearError: clearError,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
