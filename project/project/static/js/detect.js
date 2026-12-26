(function () {
  const fileInput = document.getElementById("soilFileInput");
  const previewImg = document.getElementById("soilPreviewImg");
  const placeholder = document.getElementById("previewPlaceholder");
  const scanFrame = document.getElementById("scanFrame");
  const detectInputCard = document.getElementById("detectInputCard");
  const collectionMethodInput = document.getElementById("collectionMethodInput");
  const analyzeBtn = document.getElementById("analyzeBtn");
  const detectForm = document.getElementById("detectForm");
  const skeletonBox = document.getElementById("resultSkeleton");
  const resultsSection = document.getElementById("resultsSection");
  const askAiBtn = document.getElementById("askAiResultBtn");

  if (!detectForm) return;

  let capturedBlob = null;
  let capturedMethod = "Image Upload";
  let liveCamera = null;
  let probDonutChart = null;
  let radarChart = null;
  let lastResultData = null;

  const CROP_ICONS = {
    Rice: "bi-droplet-fill text-info",
    Wheat: "bi-brightness-high-fill text-warning",
    Maize: "bi-sun-fill text-warning",
    Cotton: "bi-cloud-fill text-primary",
    Sugarcane: "bi-tree-fill text-success",
    Chickpea: "bi-circle-half text-warning",
    Groundnut: "bi-flower3 text-danger",
    Millet: "bi-wind text-secondary",
    Sorghum: "bi-flower1 text-warning",
    Tomato: "bi-heart-fill text-danger",
  };

  function getContrastTextColor(hex) {
    if (!hex || !hex.startsWith("#") || hex.length < 7) return "#ffffff";
    const r = parseInt(hex.slice(1, 3), 16);
    const g = parseInt(hex.slice(3, 5), 16);
    const b = parseInt(hex.slice(5, 7), 16);
    const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
    return lum > 0.62 ? "#111111" : "#ffffff";
  }

  function getThemeChartColors() {
    const isDark = document.documentElement.getAttribute("data-bs-theme") === "dark";
    return {
      text: isDark ? "#e2efe5" : "#223326",
      grid: isDark ? "rgba(255, 255, 255, 0.16)" : "rgba(0, 0, 0, 0.12)",
    };
  }

  function showPreviewUrl(url) {
    previewImg.src = url;
    previewImg.classList.remove("d-none");
    placeholder.classList.add("d-none");
    analyzeBtn.disabled = false;
  }

  if (window.SoilLiveCamera && detectInputCard && window.SOILPRINT_CAMERA_URLS) {
    liveCamera = new window.SoilLiveCamera({
      root: detectInputCard,
      urls: window.SOILPRINT_CAMERA_URLS,
      autoSubmitOnPredict: false,
      onCaptured: (blob, methodLabel, previewUrl) => {
        capturedBlob = blob;
        capturedMethod = methodLabel;
        if (collectionMethodInput) collectionMethodInput.value = methodLabel;
        fileInput.value = "";
        showPreviewUrl(previewUrl);
      },
      onCleared: () => {
        capturedBlob = null;
        if (!fileInput.files[0]) {
          capturedMethod = "Image Upload";
          if (collectionMethodInput) collectionMethodInput.value = "Image Upload";
          analyzeBtn.disabled = true;
        }
      },
    });
  }

  fileInput.addEventListener("change", async () => {
    const file = fileInput.files[0];
    if (!file) return;
    if (file.size === 0) {
      window.showToast("Selected image file is empty.", "error");
      fileInput.value = "";
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      window.showToast("Image must be 5 MB or smaller.", "error");
      fileInput.value = "";
      return;
    }
    if (liveCamera) {
      await liveCamera.stopCamera({ silent: true });
    }
    capturedBlob = null;
    capturedMethod = "Image Upload";
    if (collectionMethodInput) collectionMethodInput.value = "Image Upload";
    showPreviewUrl(URL.createObjectURL(file));
  });

  function setStepState(stepIdx) {
    document.querySelectorAll("#scanSteps .step-item").forEach((el, idx) => {
      el.classList.remove("active", "done");
      const icon = el.querySelector("i");
      if (idx < stepIdx) {
        el.classList.add("done");
        icon.className = "bi bi-check-circle-fill text-success";
      } else if (idx === stepIdx) {
        el.classList.add("active");
        icon.className = "bi bi-check-circle text-primary";
      } else {
        icon.className = "bi bi-circle text-muted";
      }
    });
  }

  function renderMiniRing(pct, colorHex, labelText) {
    const circ = 201;
    const clamped = Math.max(0, Math.min(100, pct));
    const targetOffset = circ - (circ * clamped) / 100;
    return `
      <div class="ring-meter">
        <svg viewBox="0 0 78 78">
          <circle class="ring-bg" cx="39" cy="39" r="32"></circle>
          <circle class="ring-fg" cx="39" cy="39" r="32" stroke="${colorHex}" style="stroke-dashoffset:${targetOffset};"></circle>
        </svg>
        <div class="ring-label">${labelText}</div>
      </div>`;
  }

  function wrapRadarLabels(labels) {
    return (labels || []).map((lbl) => {
      const words = String(lbl).trim().split(/\s+/);
      if (words.length <= 1) return lbl;
      const mid = Math.ceil(words.length / 2);
      return [words.slice(0, mid).join(" "), words.slice(mid).join(" ")];
    });
  }

  function buildRadarChart(radar) {
    const radCtx = document.getElementById("radarChart");
    if (!radCtx) return;
    if (radarChart) radarChart.destroy();
    const theme = getThemeChartColors();
    radarChart = new Chart(radCtx, {
      type: "radar",
      data: {
        labels: wrapRadarLabels(radar.labels),
        datasets: [
          {
            label: "Soil Fingerprint",
            data: radar.scores || [],
            backgroundColor: "rgba(2, 136, 209, 0.24)",
            borderColor: "#0288d1",
            borderWidth: 2,
            pointBackgroundColor: ["#2e7d32", "#795548", "#f57c00", "#fbc02d", "#7b1fa2", "#0288d1"],
            pointRadius: 5,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: { padding: { top: 24, right: 32, bottom: 24, left: 32 } },
        animation: false,
        plugins: { legend: { display: false } },
        scales: {
          r: {
            min: 0,
            max: 100,
            grid: { color: theme.grid },
            angleLines: { color: theme.grid },
            pointLabels: {
              color: theme.text,
              font: { size: 10, weight: "600" },
              padding: 8,
            },
            ticks: {
              stepSize: 25,
              showLabelBackdrop: false,
              color: theme.text,
              font: { size: 10 },
            },
          },
        },
      },
    });
  }

  function renderResults(data) {
    lastResultData = data;
    if (skeletonBox) skeletonBox.classList.add("d-none");
    resultsSection.classList.remove("d-none");

    // Hero Card: Soil image, Dominant-colored badge, Confidence Gauge
    const resHeroImg = document.getElementById("resHeroImg");
    if (resHeroImg && data.image_url) resHeroImg.src = data.image_url;

    const soilBadge = document.getElementById("resSoilBadge");
    const domColors = data.fingerprint.dominant_colors || [];
    const primaryHex = domColors.length ? domColors[0].hex : "#2e7d32";
    soilBadge.textContent = data.soil_type;
    soilBadge.style.backgroundColor = primaryHex;
    soilBadge.style.color = getContrastTextColor(primaryHex);

    document.getElementById("resCropGroup").textContent = `Crop Soil Group: ${data.crop_soil_type}`;
    document.getElementById("resPdfLink").href = data.pdf_url;
    document.getElementById("resDetailLink").href = data.detail_url;

    const conf = Number(data.confidence || 0);
    document.getElementById("resConfidence").textContent = conf.toFixed(1) + "%";
    const gaugeCircle = document.getElementById("gaugeCircle");
    if (gaugeCircle) {
      const circumference = 314;
      gaugeCircle.style.strokeDashoffset = String(circumference - (circumference * Math.min(100, conf)) / 100);
    }

    // Dominant Color Swatches
    const swatchesEl = document.getElementById("swatchList");
    swatchesEl.innerHTML = "";
    domColors.forEach((c) => {
      const div = document.createElement("div");
      div.className = "swatch-pill";
      div.innerHTML = `
        <span class="swatch-box" style="background:${c.hex}"></span>
        <div class="small flex-grow-1">
          <div class="fw-semibold">${c.label}</div>
          <div class="text-muted">${c.hex} &middot; ${c.percentage}%</div>
        </div>`;
      swatchesEl.appendChild(div);
    });

    const emb = data.fingerprint.cnn_embedding || {};
    document.getElementById("cnnSummary").textContent =
      `MobileNetV2 ${emb.dim || 1280}-D embedding | L2 Norm: ${emb.l2_norm || "-"} | Mean: ${emb.mean || "-"}`;

    // Texture Animated Rings (Contrast, Homogeneity, Energy)
    const glcm = data.fingerprint.glcm || {};
    const contrastPct = Math.min(100, ((Number(glcm.contrast || 0)) / 25.0) * 100);
    const homogPct = Math.min(100, (Number(glcm.homogeneity || 0)) * 100);
    const energyPct = Math.min(100, (Number(glcm.energy || 0)) * 100);
    const texMetersEl = document.getElementById("textureMeters");
    texMetersEl.innerHTML = `
      <div class="col-4 text-center">
        ${renderMiniRing(contrastPct, "#f57c00", Number(glcm.contrast || 0).toFixed(2))}
        <div class="small fw-semibold mt-1">Contrast</div>
      </div>
      <div class="col-4 text-center">
        ${renderMiniRing(homogPct, "#0288d1", `${homogPct.toFixed(0)}%`)}
        <div class="small fw-semibold mt-1">Homogeneity</div>
      </div>
      <div class="col-4 text-center">
        ${renderMiniRing(energyPct, "#7b1fa2", `${energyPct.toFixed(0)}%`)}
        <div class="small fw-semibold mt-1">Energy</div>
      </div>`;

    // Class Probability Donut Chart (NO bar chart!)
    const classProbs = data.fingerprint.class_probabilities || {};
    const probLabels = Object.keys(classProbs);
    const probVals = Object.values(classProbs);
    const donutCtx = document.getElementById("classDonutChart");
    if (probDonutChart) probDonutChart.destroy();
    const theme = getThemeChartColors();
    probDonutChart = new Chart(donutCtx, {
      type: "doughnut",
      data: {
        labels: probLabels,
        datasets: [{
          data: probVals,
          backgroundColor: ["#2e7d32", "#0288d1", "#f57c00", "#fbc02d", "#7b1fa2", "#795548", "#26a69a"],
          borderWidth: 2,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: { position: "bottom", labels: { color: theme.text, boxWidth: 12, font: { size: 11 } } },
        },
      },
    });

    // Fixed Soil Fingerprint Radar
    buildRadarChart(data.fingerprint.radar || { labels: [], scores: [] });

    // Top 3 Crop Cards with Suitability Rings & Crop Icons
    const cropsEl = document.getElementById("topCropsList");
    cropsEl.innerHTML = "";
    const ringPalette = ["#2e7d32", "#0288d1", "#f57c00"];
    (data.top_3_crops || []).forEach((item, idx) => {
      const iconCls = CROP_ICONS[item.crop] || "bi-flower2 text-success";
      const card = document.createElement("div");
      card.className = "col-md-4";
      card.innerHTML = `
        <div class="glass-card p-3 h-100 text-center">
          <div class="d-flex justify-content-between align-items-center mb-2">
            <span class="badge bg-grad-sky">#${idx + 1}</span>
            <i class="bi ${iconCls} fs-4"></i>
          </div>
          ${renderMiniRing(Number(item.score || 0), ringPalette[idx] || "#2e7d32", `${item.score}%`)}
          <h5 class="fw-bold mt-2 mb-1">${item.crop}</h5>
          <div class="small text-muted">${item.season}</div>
        </div>`;
      cropsEl.appendChild(card);
    });

    // Fertilizer, Irrigation & Sowing Tips Cards
    const adv = data.advisory || {};
    const tipsEl = document.getElementById("advisoryTipsGrid");
    const tips = [
      { title: "Fertilizer Schedule", icon: "bi-bag-plus-fill", color: "border-success text-success", text: adv.fertilizer || "-" },
      { title: "Irrigation Plan", icon: "bi-droplet-fill", color: "border-info text-info", text: adv.irrigation || "-" },
      { title: "Sowing Window", icon: "bi-calendar-check-fill", color: "border-warning text-warning", text: adv.season || "-" },
    ];
    tipsEl.innerHTML = "";
    tips.forEach((tip) => {
      const col = document.createElement("div");
      col.className = "col-md-4";
      col.innerHTML = `
        <div class="glass-card p-3 h-100 border-start border-4 ${tip.color.split(' ')[0]}">
          <div class="fw-bold mb-1 ${tip.color.split(' ')[1]}"><i class="bi ${tip.icon} me-1"></i>${tip.title}</div>
          <div class="small text-body">${tip.text}</div>
        </div>`;
      tipsEl.appendChild(col);
    });

    const aiPanel = document.getElementById("detectAiAdvicePanel");
    if (aiPanel && window.SoilPrintAiAdvice) {
      aiPanel.dataset.aiEndpoint = data.ai_advice_url || "";
      window.SoilPrintAiAdvice.bind(aiPanel, () => lastResultData?.ai_advice_url || "");
      if (data.ai_advisory && data.ai_advisory.is_ai) {
        window.SoilPrintAiAdvice.render(aiPanel, data.ai_advisory);
      } else {
        window.SoilPrintAiAdvice.reset(aiPanel);
      }
    }

    resultsSection.scrollIntoView({ behavior: "auto", block: "start" });
  }

  if (askAiBtn) {
    askAiBtn.addEventListener("click", () => {
      if (!lastResultData) return;
      const msg = `Explain my ${lastResultData.soil_type} (${lastResultData.confidence}%) result and how to grow ${lastResultData.recommended_crop}.`;
      if (window.openSoilPrintAssistantWithPrompt) {
        window.openSoilPrintAssistantWithPrompt(
          msg,
          `${lastResultData.soil_type} -> ${lastResultData.recommended_crop} (${lastResultData.confidence}%)`
        );
      }
    });
  }

  // Re-theme radar/donut colors on dark/light toggle
  const themeBtn = document.getElementById("themeToggleBtn");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      setTimeout(() => {
        if (lastResultData) {
          buildRadarChart(lastResultData.fingerprint.radar || { labels: [], scores: [] });
        }
      }, 40);
    });
  }

  detectForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData(detectForm);
    if (capturedBlob && capturedBlob.size > 0) {
      const fname = capturedMethod === "Mobile IP Webcam" ? "ip_webcam_soil.jpg" : "laptop_webcam_soil.jpg";
      formData.set("image", capturedBlob, fname);
      formData.set("collection_method", capturedMethod || "Laptop Webcam");
    } else if (fileInput.files[0]) {
      formData.set("collection_method", "Image Upload");
    } else {
      window.showToast("Please upload or capture a soil image first.", "warning");
      return;
    }

    const savedLang = localStorage.getItem("soilprint_chat_lang");
    if (savedLang) formData.set("language", savedLang);

    const originalBtnHtml = analyzeBtn.innerHTML;
    analyzeBtn.disabled = true;
    analyzeBtn.textContent = "Analyzing Soil...";
    resultsSection.classList.add("d-none");
    if (skeletonBox) skeletonBox.classList.remove("d-none");
    setStepState(0);

    try {
      const resp = await fetch(detectForm.action, {
        method: "POST",
        body: formData,
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Detection failed.");
      setStepState(4);
      renderResults(data);
      window.showToast(`Soil classified as ${data.soil_type} (${data.confidence}%)!`, "success");
    } catch (err) {
      if (skeletonBox) skeletonBox.classList.add("d-none");
      window.showToast(err.message, "error");
    } finally {
      analyzeBtn.innerHTML = originalBtnHtml;
      analyzeBtn.disabled = false;
    }
  });
})();
