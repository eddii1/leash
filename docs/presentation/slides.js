"use strict";

(() => {
  const slides = [...document.querySelectorAll(".slide")];
  const dots = document.getElementById("dots");
  const counter = document.getElementById("counter");
  const prev = document.getElementById("prev");
  const next = document.getElementById("next");
  let current = 0;
  let touchStart = null;

  const fromHash = () => {
    const n = Number(location.hash.replace("#", ""));
    return Number.isInteger(n) && n >= 1 && n <= slides.length ? n - 1 : 0;
  };

  const dotButtons = slides.map((slide, i) => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-label", `Go to slide ${i + 1}: ${slide.dataset.title}`);
    button.addEventListener("click", () => show(i));
    dots.append(button);
    return button;
  });

  function show(index, updateHash = true) {
    current = Math.max(0, Math.min(slides.length - 1, index));
    slides.forEach((slide, i) => {
      slide.classList.toggle("active", i === current);
      slide.setAttribute("aria-hidden", i === current ? "false" : "true");
    });
    dotButtons.forEach((button, i) => {
      button.classList.toggle("active", i === current);
      button.setAttribute("aria-current", i === current ? "page" : "false");
    });
    counter.textContent = `${current + 1} / ${slides.length}`;
    prev.disabled = current === 0;
    next.disabled = current === slides.length - 1;
    document.title = `${slides[current].dataset.title} · Leash`;
    if (updateHash) history.replaceState(null, "", `#${current + 1}`);
  }

  prev.addEventListener("click", () => show(current - 1));
  next.addEventListener("click", () => show(current + 1));
  window.addEventListener("hashchange", () => show(fromHash(), false));

  document.addEventListener("keydown", (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    const key = event.key.toLowerCase();
    if (["arrowright", "arrowdown", "pagedown", " "].includes(key)) {
      event.preventDefault();
      show(current + 1);
    } else if (["arrowleft", "arrowup", "pageup"].includes(key)) {
      event.preventDefault();
      show(current - 1);
    } else if (key === "home") {
      event.preventDefault();
      show(0);
    } else if (key === "end") {
      event.preventDefault();
      show(slides.length - 1);
    } else if (key === "f") {
      event.preventDefault();
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen?.();
    } else if (key === "p") {
      event.preventDefault();
      window.print();
    }
  });

  document.addEventListener("touchstart", (event) => {
    touchStart = event.changedTouches[0]?.clientX ?? null;
  }, { passive: true });
  document.addEventListener("touchend", (event) => {
    if (touchStart === null) return;
    const distance = (event.changedTouches[0]?.clientX ?? touchStart) - touchStart;
    if (Math.abs(distance) > 55) show(current + (distance < 0 ? 1 : -1));
    touchStart = null;
  }, { passive: true });

  // ?clean hides the navigation, for slide thumbnails.
  if (new URLSearchParams(location.search).has("clean")) document.body.classList.add("clean");
  show(fromHash(), false);
})();
