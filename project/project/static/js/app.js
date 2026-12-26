(function () {
  const html = document.documentElement;
  const savedTheme = localStorage.getItem("soilprint_theme") === "dark" ? "dark" : "light";
  html.setAttribute("data-bs-theme", savedTheme);

  const toggleBtn = document.getElementById("themeToggleBtn");
  const updateToggleIcon = (theme) => {
    if (!toggleBtn) return;
    toggleBtn.innerHTML =
      theme === "dark"
        ? '<i class="bi bi-sun-fill"></i>'
        : '<i class="bi bi-moon-stars-fill"></i>';
    toggleBtn.setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
  };
  const syncChartTheme = (theme) => {
    if (!window.Chart) return;
    Chart.defaults.animation = false;
    const textColor = theme === "dark" ? "#dce7dc" : "#334237";
    const gridColor = theme === "dark" ? "rgba(220,231,220,.16)" : "rgba(51,66,55,.12)";
    Chart.defaults.color = textColor;
    Chart.defaults.borderColor = gridColor;
    Object.values(Chart.instances || {}).forEach((chart) => {
      chart.options.color = textColor;
      if (chart.options.plugins && chart.options.plugins.legend) {
        chart.options.plugins.legend.labels = chart.options.plugins.legend.labels || {};
        chart.options.plugins.legend.labels.color = textColor;
      }
      Object.values(chart.options.scales || {}).forEach((scale) => {
        scale.ticks = scale.ticks || {};
        scale.ticks.color = textColor;
        if (scale.grid) scale.grid.color = gridColor;
        if (scale.angleLines) scale.angleLines.color = gridColor;
        if (scale.pointLabels) scale.pointLabels.color = textColor;
      });
      chart.update("none");
    });
  };
  updateToggleIcon(savedTheme);
  syncChartTheme(savedTheme);

  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      const next = html.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
      html.setAttribute("data-bs-theme", next);
      localStorage.setItem("soilprint_theme", next);
      updateToggleIcon(next);
      syncChartTheme(next);
    });
  }

  // Collapsible Sidebar (Desktop & Mobile)
  const sidebar = document.getElementById("appSidebar");
  const sidebarToggle = document.getElementById("sidebarToggleBtn");
  const mobileSidebarBtn = document.getElementById("mobileSidebarBtn");
  if (sidebar) {
    if (localStorage.getItem("soilprint_sidebar_collapsed") === "1") {
      sidebar.classList.add("collapsed");
    }
    if (sidebarToggle) {
      sidebarToggle.setAttribute("aria-label", sidebar.classList.contains("collapsed") ? "Expand sidebar" : "Collapse sidebar");
    }
    if (sidebarToggle) {
      sidebarToggle.addEventListener("click", () => {
        sidebar.classList.toggle("collapsed");
        sidebarToggle.setAttribute("aria-label", sidebar.classList.contains("collapsed") ? "Expand sidebar" : "Collapse sidebar");
        localStorage.setItem(
          "soilprint_sidebar_collapsed",
          sidebar.classList.contains("collapsed") ? "1" : "0"
        );
      });
    }
    if (mobileSidebarBtn) {
      mobileSidebarBtn.addEventListener("click", () => {
        const isOpen = sidebar.classList.toggle("mobile-open");
        mobileSidebarBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
      });
    }
  }

  // Static Stat Card Values (no count-up animation)
  document.querySelectorAll("[data-countup]").forEach((el) => {
    const target = el.getAttribute("data-countup") || "0";
    const suffix = el.getAttribute("data-suffix") || "";
    el.textContent = target + suffix;
  });

  // Toast Helper
  window.showToast = function (message, category = "success") {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const bgClass =
      category === "error" || category === "danger"
        ? "text-bg-danger"
        : category === "warning"
        ? "text-bg-warning"
        : category === "info"
        ? "text-bg-info"
        : "text-bg-success";

    const toastEl = document.createElement("div");
    toastEl.className = `toast align-items-center ${bgClass} border-0`;
    toastEl.setAttribute("role", "alert");
    toastEl.innerHTML = `
      <div class="d-flex">
        <div class="toast-body">${message}</div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
      </div>`;
    container.appendChild(toastEl);
    const toast = new bootstrap.Toast(toastEl, { delay: 4000 });
    toast.show();
    toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
  };

  document.querySelectorAll(".auto-toast").forEach((el) => {
    new bootstrap.Toast(el, { delay: 4200 }).show();
  });

  // Password Show/Hide Eye Toggle & Strength Hint on every password field
  document.querySelectorAll('input[type="password"]').forEach((pwdInput) => {
    if (pwdInput.closest(".input-group")) return;
    const wrapper = document.createElement("div");
    wrapper.className = "input-group";
    pwdInput.parentNode.insertBefore(wrapper, pwdInput);
    wrapper.appendChild(pwdInput);

    const eyeBtn = document.createElement("button");
    eyeBtn.type = "button";
    eyeBtn.className = "btn btn-outline-secondary";
    eyeBtn.setAttribute("aria-label", "Show password");
    eyeBtn.setAttribute("aria-pressed", "false");
    eyeBtn.innerHTML = '<i class="bi bi-eye"></i>';
    eyeBtn.addEventListener("click", () => {
      const hidden = pwdInput.type === "password";
      pwdInput.type = hidden ? "text" : "password";
      eyeBtn.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
      eyeBtn.setAttribute("aria-pressed", hidden ? "true" : "false");
      eyeBtn.innerHTML = hidden ? '<i class="bi bi-eye-slash"></i>' : '<i class="bi bi-eye"></i>';
    });
    wrapper.appendChild(eyeBtn);

    if (pwdInput.getAttribute("data-strength") === "true") {
      const hint = document.createElement("div");
      hint.className = "form-text small mt-1";
      hint.textContent = "Use 8+ chars with letters, numbers, and a symbol.";
      wrapper.parentNode.insertBefore(hint, wrapper.nextSibling);
      pwdInput.addEventListener("input", () => {
        const v = pwdInput.value;
        let score = 0;
        if (v.length >= 8) score++;
        if (/[A-Z]/.test(v) && /[a-z]/.test(v)) score++;
        if (/\d/.test(v)) score++;
        if (/[^A-Za-z0-9]/.test(v)) score++;
        if (!v) {
          hint.className = "form-text small mt-1";
          hint.textContent = "Use 8+ chars with letters, numbers, and a symbol.";
        } else if (score <= 1) {
          hint.className = "form-text small mt-1 text-danger fw-semibold";
          hint.textContent = "Strength: Weak — add uppercase, numbers, or symbols.";
        } else if (score <= 2) {
          hint.className = "form-text small mt-1 text-warning fw-semibold";
          hint.textContent = "Strength: Fair — almost there.";
        } else {
          hint.className = "form-text small mt-1 text-success fw-semibold";
          hint.textContent = "Strength: Strong";
        }
      });
    }
  });

  // Loading state for standard forms
  document.querySelectorAll("form[data-loading]").forEach((form) => {
    form.addEventListener("submit", () => {
      const btn = form.querySelector('button[type="submit"]');
      if (btn && !btn.disabled) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Processing...';
      }
    });
  });

  // PWA Service Worker & Install Prompt
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  let deferredPrompt = null;
  const installBtn = document.getElementById("installPwaBtn");
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    if (installBtn) {
      installBtn.classList.remove("d-none");
      installBtn.addEventListener("click", async () => {
        if (!deferredPrompt) return;
        deferredPrompt.prompt();
        await deferredPrompt.userChoice;
        deferredPrompt = null;
        installBtn.classList.add("d-none");
      });
    }
  });

  // Shared On-Demand AI Advisory Panel helper
  function getCsrfFromCookie() {
    const cookie = document.cookie.split("; ").find((r) => r.startsWith("csrftoken="));
    return cookie ? decodeURIComponent(cookie.split("=")[1]) : "";
  }

  window.SoilPrintAiAdvice = {
    _renderAiFields(root, adv) {
      const aiBox = root.querySelector('[data-ai-role="ai-box"]');
      const staticBox = root.querySelector('[data-ai-role="static-box"]');
      const badge = root.querySelector('[data-ai-role="badge"]');
      const statusEl = root.querySelector('[data-ai-role="status"]');
      if (!aiBox || !adv) return;

      ["fertilizer_plan", "irrigation_schedule", "sowing_window", "pest_and_disease", "soil_improvement_tip", "safety_note"].forEach((key) => {
        const el = aiBox.querySelector(`[data-ai-field="${key}"]`);
        if (el) el.textContent = adv[key] || "";
      });

      const notesEl = aiBox.querySelector('[data-ai-role="crop-notes"]');
      if (notesEl) {
        notesEl.innerHTML = "";
        const notes = Array.isArray(adv.crop_notes) ? adv.crop_notes : [];
        if (notes.length) {
          const wrap = document.createElement("div");
          wrap.className = "border rounded p-2 bg-body-tertiary";
          const hdr = document.createElement("div");
          hdr.className = "fw-bold mb-1";
          hdr.textContent = "Per-Crop Notes";
          wrap.appendChild(hdr);
          notes.forEach((cn) => {
            const row = document.createElement("div");
            row.className = "mb-1";
            const strong = document.createElement("strong");
            strong.textContent = `${cn.crop || ""}: `;
            row.appendChild(strong);
            row.appendChild(
              document.createTextNode(
                `${cn.fertilizer || ""} | ${cn.irrigation || ""} | ${cn.season || ""} | Pests: ${cn.pest_watch || ""}`
              )
            );
            wrap.appendChild(row);
          });
          notesEl.appendChild(wrap);
        }
      }

      if (staticBox) staticBox.classList.add("d-none");
      aiBox.classList.remove("d-none");
      if (badge) {
        badge.className = "badge text-bg-primary";
        badge.textContent = "AI-generated advice";
      }
      if (statusEl) {
        const langName = adv.language_name || adv.language || "";
        const modelName = adv.model ? ` · ${adv.model}` : "";
        statusEl.textContent = `${langName}${modelName}`;
      }
    },

    _showFallback(root, message) {
      const aiBox = root.querySelector('[data-ai-role="ai-box"]');
      const staticBox = root.querySelector('[data-ai-role="static-box"]');
      const badge = root.querySelector('[data-ai-role="badge"]');
      const statusEl = root.querySelector('[data-ai-role="status"]');
      if (aiBox) aiBox.classList.add("d-none");
      if (staticBox) staticBox.classList.remove("d-none");
      if (badge) {
        badge.className = "badge text-bg-secondary";
        badge.textContent = "Standard advisory";
      }
      if (statusEl) {
        statusEl.textContent = message || "AI advice unavailable, showing standard advisory";
      }
    },

    resetToStatic(root) {
      if (!root) return;
      const aiBox = root.querySelector('[data-ai-role="ai-box"]');
      const staticBox = root.querySelector('[data-ai-role="static-box"]');
      const badge = root.querySelector('[data-ai-role="badge"]');
      const statusEl = root.querySelector('[data-ai-role="status"]');
      if (aiBox) aiBox.classList.add("d-none");
      if (staticBox) staticBox.classList.remove("d-none");
      if (badge) {
        badge.className = "badge text-bg-secondary";
        badge.textContent = "Standard advisory";
      }
      if (statusEl) statusEl.textContent = "";
    },

    async fetchForLanguage(root, endpoint, lang, storedByLang) {
      if (!root || !endpoint) return;
      if (storedByLang && storedByLang[lang]) {
        this._renderAiFields(root, storedByLang[lang]);
        return;
      }

      const statusEl = root.querySelector('[data-ai-role="status"]');
      if (statusEl) statusEl.textContent = "Generating AI advice...";

      try {
        const resp = await fetch(endpoint, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfFromCookie(),
            "X-Requested-With": "XMLHttpRequest",
          },
          body: JSON.stringify({ language: lang }),
        });
        const data = await resp.json();
        if (resp.ok && data && data.is_ai && data.advisory) {
          if (storedByLang) storedByLang[lang] = data.advisory;
          this._renderAiFields(root, data.advisory);
        } else {
          this._showFallback(root, (data && data.label) || "AI advice unavailable, showing standard advisory");
        }
      } catch (_) {
        this._showFallback(root, "AI advice unavailable, showing standard advisory");
      }
    },

    init(root, getEndpointFn, storedByLang = {}) {
      if (!root) return;
      const langSelect = root.querySelector('[data-ai-role="lang-select"]');
      const savedLang = localStorage.getItem("soilprint_chat_lang");
      if (langSelect && savedLang && Array.from(langSelect.options).some((o) => o.value === savedLang)) {
        langSelect.value = savedLang;
      }

      const activeLang = langSelect ? langSelect.value : "en-US";
      const endpoint = typeof getEndpointFn === "function" ? getEndpointFn() : root.dataset.aiEndpoint;

      if (langSelect && langSelect.dataset.bound !== "1") {
        langSelect.dataset.bound = "1";
        langSelect.addEventListener("change", () => {
          const nextLang = langSelect.value || "en-US";
          const url = typeof getEndpointFn === "function" ? getEndpointFn() : root.dataset.aiEndpoint;
          this.fetchForLanguage(root, url, nextLang, storedByLang);
        });
      }

      if (endpoint) {
        this.fetchForLanguage(root, endpoint, activeLang, storedByLang);
      }
    },
  };
})();
