// Initialise Mermaid so the <div class="mermaid"> blocks
// produced by pymdownx.superfences are rendered on page load
// AND on subsequent client-side navigation (mkdocs-material's
// instant-loading swaps content without a full page reload).

(function () {
  function initMermaid() {
    if (typeof window.mermaid === "undefined") return;
    window.mermaid.initialize({
      startOnLoad: false,
      theme:
        document.body.getAttribute("data-md-color-scheme") === "slate"
          ? "dark"
          : "default",
      themeVariables: {
        fontSize: "18px",
        fontFamily: "'Roboto', 'Helvetica Neue', Arial, sans-serif",
      },
      flowchart: {
        nodeSpacing: 60,
        rankSpacing: 70,
        padding: 16,
        useMaxWidth: true,
        htmlLabels: true,
        wrappingWidth: 260,
      },
      sequence: {
        actorFontSize: 16,
        noteFontSize: 15,
        messageFontSize: 15,
        wrap: true,
        width: 170,
      },
    });
    window.mermaid.run({ querySelector: ".mermaid" });
  }

  // First load.
  document.addEventListener("DOMContentLoaded", initMermaid);

  // Instant navigation (mkdocs-material).
  if (typeof window.document$ !== "undefined") {
    window.document$.subscribe(initMermaid);
  }
})();
