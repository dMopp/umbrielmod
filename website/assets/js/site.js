// UmbrielMod website: the only script, loaded from the site itself.
// The site works without it; it adds copy buttons and respects reduced motion.
"use strict";

document.addEventListener("DOMContentLoaded", () => {
  // Visitors who ask for less motion get the video paused; its controls start it.
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    for (const video of document.querySelectorAll("video[autoplay]")) {
      video.removeAttribute("autoplay");
      video.pause();
    }
  }

  // A "Copy" button on every code block.
  if (!navigator.clipboard) return;
  for (const block of document.querySelectorAll(".code")) {
    const code = block.querySelector("code");
    if (!code) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "copy";
    button.textContent = "Copy";
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(code.textContent.replace(/\n$/, ""));
        button.textContent = "Copied";
      } catch {
        button.textContent = "Copy failed";
      }
      setTimeout(() => { button.textContent = "Copy"; }, 2000);
    });
    block.appendChild(button);
  }
});
