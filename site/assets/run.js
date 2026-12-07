// Copy-to-clipboard for the evaluator guide's command blocks (site/run.html).
(function () {
  Array.prototype.forEach.call(document.querySelectorAll(".code-wrap .copy-btn"), function (btn) {
    btn.addEventListener("click", function () {
      var pre = btn.parentNode.querySelector("pre.code");
      if (!pre || !navigator.clipboard) return;
      navigator.clipboard.writeText(pre.innerText).then(function () {
        var original = btn.textContent;
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        setTimeout(function () {
          btn.textContent = original;
          btn.classList.remove("is-copied");
        }, 1400);
      }).catch(function () {});
    });
  });
})();
