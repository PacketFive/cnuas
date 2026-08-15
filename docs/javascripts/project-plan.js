/*
 * Cnuas project plan viewer.
 *
 * Embeds the roadmap SVG that scripts/roadmap/export_project_plan.py renders and
 * gives it pan and zoom inside a fixed viewport. The chart is not drawn here:
 * the SVG on screen and the PDF download come from the same generated file, so
 * they cannot disagree.
 */
(function () {
  "use strict";

  var MIN_SCALE = 0.15;
  var MAX_SCALE = 6;
  var ZOOM_STEP = 1.25;

  function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
  }

  function setup(root) {
    var stage = root.querySelector(".cnuas-plan__stage");
    var canvas = root.querySelector(".cnuas-plan__canvas");
    var svgUrl = root.getAttribute("data-svg");
    var metaUrl = root.getAttribute("data-meta");
    if (!stage || !canvas || !svgUrl) {
      return;
    }

    var view = { scale: 1, x: 0, y: 0, fit: 1 };
    var natural = { w: 0, h: 0 };

    function apply() {
      canvas.style.transform =
        "translate(" + view.x + "px," + view.y + "px) scale(" + view.scale + ")";
      var readout = root.querySelector("[data-role=zoom]");
      if (readout) {
        readout.textContent = Math.round(view.scale * 100) + "%";
      }
    }

    /*
     * Fit the width, not the whole chart. The roadmap is far taller than it is
     * wide, so fitting both axes into a viewport the height of an embedded film
     * shrinks the cards below readable size. Fitting the width keeps a lane
     * legible and leaves the vertical axis to panning.
     */
    function fit() {
      if (!natural.w || !natural.h) {
        return;
      }
      var box = stage.getBoundingClientRect();
      view.fit = clamp(box.width / natural.w, MIN_SCALE, 1);
      view.scale = view.fit;
      view.x = (box.width - natural.w * view.scale) / 2;
      view.y = 0;
      apply();
    }

    /* Zoom about a point so the content under the cursor stays under it. */
    function zoomAt(factor, px, py) {
      var next = clamp(view.scale * factor, MIN_SCALE, MAX_SCALE);
      if (next === view.scale) {
        return;
      }
      var ratio = next / view.scale;
      view.x = px - (px - view.x) * ratio;
      view.y = py - (py - view.y) * ratio;
      view.scale = next;
      apply();
    }

    function zoomCentre(factor) {
      var box = stage.getBoundingClientRect();
      zoomAt(factor, box.width / 2, box.height / 2);
    }

    fetch(svgUrl)
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.text();
      })
      .then(function (markup) {
        canvas.innerHTML = markup;
        var svg = canvas.querySelector("svg");
        if (!svg) {
          throw new Error("no svg in " + svgUrl);
        }
        natural.w = parseFloat(svg.getAttribute("width")) || svg.clientWidth;
        natural.h = parseFloat(svg.getAttribute("height")) || svg.clientHeight;
        svg.removeAttribute("width");
        svg.removeAttribute("height");
        svg.style.width = natural.w + "px";
        svg.style.height = natural.h + "px";
        svg.style.display = "block";
        root.classList.add("is-ready");
        fit();
      })
      .catch(function (error) {
        canvas.innerHTML =
          '<p class="cnuas-plan__error">The roadmap graphic could not be loaded (' +
          String(error.message) +
          "). It is available as a PDF download.</p>";
      });

    stage.addEventListener(
      "wheel",
      function (event) {
        event.preventDefault();
        var box = stage.getBoundingClientRect();
        zoomAt(
          event.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP,
          event.clientX - box.left,
          event.clientY - box.top
        );
      },
      { passive: false }
    );

    /*
     * Every card is a link to its issue, so refusing to drag from a link would
     * leave almost no draggable surface. Instead the drag always starts, and a
     * pointer that travelled further than DRAG_SLOP suppresses the click that
     * follows, so a drag pans and a click still opens the issue.
     */
    var DRAG_SLOP = 4;
    var drag = null;
    var suppressClick = false;

    stage.addEventListener("pointerdown", function (event) {
      if (event.button !== 0 && event.pointerType === "mouse") {
        return;
      }
      drag = {
        x: event.clientX - view.x,
        y: event.clientY - view.y,
        originX: event.clientX,
        originY: event.clientY,
        moved: false,
      };
      suppressClick = false;
    });

    stage.addEventListener("pointermove", function (event) {
      if (!drag) {
        return;
      }
      if (
        !drag.moved &&
        Math.abs(event.clientX - drag.originX) < DRAG_SLOP &&
        Math.abs(event.clientY - drag.originY) < DRAG_SLOP
      ) {
        return;
      }
      if (!drag.moved) {
        drag.moved = true;
        drag.pointerId = event.pointerId;
        stage.classList.add("is-dragging");
        /*
         * Capture only once a drag is real. Capturing on pointerdown would
         * retarget the click that follows a stationary press onto the stage,
         * and the card link under the cursor would never see it.
         */
        stage.setPointerCapture(event.pointerId);
      }
      view.x = event.clientX - drag.x;
      view.y = event.clientY - drag.y;
      apply();
    });

    stage.addEventListener(
      "click",
      function (event) {
        if (suppressClick) {
          event.preventDefault();
          event.stopPropagation();
          suppressClick = false;
        }
      },
      true
    );

    function endDrag(event) {
      if (!drag) {
        return;
      }
      suppressClick = drag.moved;
      drag = null;
      stage.classList.remove("is-dragging");
      if (event.pointerId !== undefined && stage.hasPointerCapture(event.pointerId)) {
        stage.releasePointerCapture(event.pointerId);
      }
    }
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);
    stage.addEventListener("pointerleave", endDrag);

    root.addEventListener("click", function (event) {
      var action = event.target.getAttribute && event.target.getAttribute("data-action");
      if (!action) {
        return;
      }
      if (action === "in") {
        zoomCentre(ZOOM_STEP);
      } else if (action === "out") {
        zoomCentre(1 / ZOOM_STEP);
      } else if (action === "fit") {
        fit();
      } else if (action === "full") {
        if (document.fullscreenElement) {
          document.exitFullscreen();
        } else if (root.requestFullscreen) {
          root.requestFullscreen();
        }
      }
    });

    window.addEventListener("resize", function () {
      if (Math.abs(view.scale - view.fit) < 0.001) {
        fit();
      }
    });
    document.addEventListener("fullscreenchange", function () {
      window.setTimeout(fit, 60);
    });

    if (metaUrl) {
      fetch(metaUrl)
        .then(function (response) {
          return response.ok ? response.json() : null;
        })
        .then(function (meta) {
          if (!meta) {
            return;
          }
          var stamp = root.querySelector("[data-role=updated]");
          if (stamp) {
            stamp.textContent = meta.generated;
          }
          var summary = root.querySelector("[data-role=summary]");
          if (summary && meta.counts) {
            summary.textContent =
              meta.epics +
              " epics, " +
              meta.tasks +
              " tasks: " +
              meta.counts.Available +
              " available, " +
              meta.counts["In Progress"] +
              " in progress, " +
              meta.counts.Planned +
              " planned, " +
              meta.counts.Blocked +
              " blocked. Source: " +
              meta.source +
              ".";
          }
        })
        .catch(function () {
          /* The stamp rendered into the page stands if the summary is missing. */
        });
    }
  }

  function init() {
    var roots = document.querySelectorAll(".cnuas-plan");
    for (var i = 0; i < roots.length; i += 1) {
      setup(roots[i]);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
