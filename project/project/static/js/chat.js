(function () {
  const fab = document.getElementById("chatFab");
  const widget = document.getElementById("chatWidget");
  const closeBtn = document.getElementById("chatCloseBtn");
  const clearBtn = document.getElementById("chatClearBtn");
  const form = document.getElementById("chatForm");
  const input = document.getElementById("chatInput");
  const messagesBox = document.getElementById("chatMessages");
  const voiceBtn = document.getElementById("chatVoiceBtn");
  const stopMicBtn = document.getElementById("stopMicBtn");
  const langSelect = document.getElementById("chatLangSelect");
  const autoSpeakToggle = document.getElementById("autoSpeakToggle");
  const stopSpeakBtn = document.getElementById("stopSpeakBtn");
  const voiceWave = document.getElementById("voiceWave");
  const listeningBanner = document.getElementById("listeningBanner");
  const interimTranscriptEl = document.getElementById("interimTranscript");
  const voiceHintNote = document.getElementById("voiceHintNote");

  if (!fab || !widget) return;

  const LANG_LABELS = {
    "en-US": "English",
    "te-IN": "Telugu",
    "hi-IN": "Hindi",
    "ta-IN": "Tamil",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
    "mr-IN": "Marathi",
    "bn-IN": "Bengali",
  };

  // Restore saved language in localStorage
  if (langSelect) {
    const savedLang = localStorage.getItem("soilprint_chat_lang");
    if (savedLang && LANG_LABELS[savedLang]) {
      langSelect.value = savedLang;
    }
    langSelect.addEventListener("change", () => {
      localStorage.setItem("soilprint_chat_lang", langSelect.value);
      hideVoiceNote();
    });
  }

  function getCsrfToken() {
    const cookie = document.cookie.split("; ").find((r) => r.startsWith("csrftoken="));
    return cookie ? cookie.split("=")[1] : "";
  }

  function showVoiceNote(msg) {
    if (!voiceHintNote) return;
    voiceHintNote.textContent = msg;
    voiceHintNote.classList.remove("d-none");
  }

  function hideVoiceNote() {
    if (!voiceHintNote) return;
    voiceHintNote.textContent = "";
    voiceHintNote.classList.add("d-none");
  }

  function setWaveActive(active) {
    if (voiceWave) voiceWave.classList.toggle("d-none", !active);
  }

  function stopSpeaking() {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setWaveActive(false);
    if (stopSpeakBtn) stopSpeakBtn.classList.add("d-none");
  }

  function findVoiceForLang(langCode) {
    if (!("speechSynthesis" in window)) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    const exact = voices.find((v) => v.lang.toLowerCase() === langCode.toLowerCase());
    if (exact) return exact;
    const prefix = langCode.split("-")[0].toLowerCase();
    return voices.find((v) => v.lang.toLowerCase().startsWith(prefix)) || null;
  }

  if ("speechSynthesis" in window && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = () => window.speechSynthesis.getVoices();
  }

  function speakText(text, langCode) {
    if (!("speechSynthesis" in window) || !text) {
      showVoiceNote("Text-to-speech is not supported in this browser.");
      return;
    }
    stopSpeaking();
    const targetLang = langCode || (langSelect ? langSelect.value : "en-US");
    const matched = findVoiceForLang(targetLang);
    if (!matched) {
      const langName = LANG_LABELS[targetLang] || targetLang;
      showVoiceNote(`No ${langName} voice installed on this device — showing text reply.`);
      return;
    }
    hideVoiceNote();

    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = targetLang;
    utter.voice = matched;
    utter.onstart = () => {
      setWaveActive(true);
      if (stopSpeakBtn) stopSpeakBtn.classList.remove("d-none");
    };
    utter.onend = () => {
      setWaveActive(false);
      if (stopSpeakBtn) stopSpeakBtn.classList.add("d-none");
    };
    utter.onerror = () => {
      setWaveActive(false);
      if (stopSpeakBtn) stopSpeakBtn.classList.add("d-none");
    };
    window.speechSynthesis.speak(utter);
  }

  function appendBubble(sender, text, withPlayBtn = true, isOffline = false) {
    const div = document.createElement("div");
    div.className = `chat-bubble ${sender}`;
    if (sender === "assistant" && isOffline) {
      const offlineBadge = document.createElement("span");
      offlineBadge.className = "badge bg-secondary-subtle text-secondary-emphasis border mb-1 d-inline-block";
      offlineBadge.style.fontSize = "0.68rem";
      offlineBadge.textContent = "Offline answer";
      div.appendChild(offlineBadge);
    }
    const bodySpan = document.createElement("div");
    bodySpan.className = "chat-text";
    bodySpan.textContent = text;
    div.appendChild(bodySpan);

    if (sender === "assistant" && withPlayBtn && "speechSynthesis" in window) {
      const actions = document.createElement("div");
      actions.className = "mt-1 d-flex gap-1 justify-content-end";
      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "btn btn-xs btn-link p-0 text-success small text-decoration-none";
      playBtn.innerHTML = '<i class="bi bi-volume-up-fill me-1"></i>Listen';
      playBtn.addEventListener("click", () => speakText(bodySpan.textContent, langSelect?.value));
      actions.appendChild(playBtn);
      div.appendChild(actions);
    }

    messagesBox.appendChild(div);
    messagesBox.scrollTop = messagesBox.scrollHeight;
    return bodySpan;
  }

  function updateDebugStatusBadge(isOffline) {
    const badge = document.getElementById("aiStatusBadge");
    if (!badge) return;
    if (isOffline) {
      badge.className = "badge text-bg-warning text-dark";
      badge.textContent = "Offline mode";
    } else {
      badge.className = "badge text-bg-success";
      badge.textContent = "AI connected";
    }
  }

  let loadedHistory = false;
  async function loadHistory() {
    if (loadedHistory) return;
    loadedHistory = true;
    try {
      const resp = await fetch("/assistant/history/");
      const data = await resp.json();
      if (data.messages && data.messages.length) {
        messagesBox.innerHTML = "";
        data.messages.forEach((m) => appendBubble(m.sender, m.message));
      }
    } catch (_) {}
  }

  function openAssistant() {
    widget.classList.add("open");
    loadHistory();
    input.focus();
  }

  window.openSoilPrintAssistantWithPrompt = function (promptText, contextLabel) {
    openAssistant();
    if (contextLabel) {
      const ctxEl = document.getElementById("chatContextLine");
      if (ctxEl) ctxEl.textContent = "Context: " + contextLabel;
    }
    if (promptText) {
      input.value = promptText;
      form.dispatchEvent(new Event("submit"));
    }
  };

  fab.addEventListener("click", () => {
    if (widget.classList.contains("open")) {
      stopSpeaking();
      widget.classList.remove("open");
    } else {
      openAssistant();
    }
  });

  closeBtn.addEventListener("click", () => {
    stopSpeaking();
    widget.classList.remove("open");
  });

  if (stopSpeakBtn) {
    stopSpeakBtn.addEventListener("click", stopSpeaking);
  }

  clearBtn.addEventListener("click", async () => {
    stopSpeaking();
    hideVoiceNote();
    await fetch("/assistant/clear/", {
      method: "POST",
      headers: { "X-CSRFToken": getCsrfToken() },
    });
    messagesBox.innerHTML =
      '<div class="chat-bubble assistant">Chat cleared. Ask your next question in any supported language!</div>';
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;

    stopSpeaking();
    appendBubble("user", text, false);
    input.value = "";

    const typing = document.createElement("div");
    typing.className = "chat-bubble assistant";
    typing.innerHTML = '<span class="small text-muted">Thinking...</span>';
    messagesBox.appendChild(typing);
    messagesBox.scrollTop = messagesBox.scrollHeight;

    const selectedLang = langSelect ? langSelect.value : "en-US";

    try {
      const resp = await fetch("/assistant/chat/stream/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
        },
        body: JSON.stringify({ message: text, language: selectedLang }),
      });

      if (!resp.ok || !resp.body) {
        throw new Error(`Server returned HTTP ${resp.status}`);
      }

      const aiErr = resp.headers.get("X-AI-Error");
      const aiMode = resp.headers.get("X-AI-Mode");
      const isOffline = aiMode === "offline" || Boolean(aiErr);
      updateDebugStatusBadge(isOffline);
      typing.remove();
      const targetSpan = appendBubble("assistant", "", true, isOffline);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let fullText = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        fullText += decoder.decode(value, { stream: true });
        targetSpan.textContent = fullText;
        messagesBox.scrollTop = messagesBox.scrollHeight;
      }

      if (autoSpeakToggle && autoSpeakToggle.checked && fullText.trim()) {
        speakText(fullText.trim(), selectedLang);
      }
    } catch (err) {
      typing.remove();
      appendBubble(
        "assistant",
        "Network error reaching SoilPrint AI endpoint. Check your server connection.",
        false
      );
    }
  });

  // Microphone Input (independent of Gemini API key!)
  let activeRecognition = null;
  let mediaRecorder = null;
  let audioStream = null;
  let isRecordingFallback = false;

  function setListeningUi(active, interim = "") {
    if (listeningBanner) listeningBanner.classList.toggle("d-none", !active);
    if (interimTranscriptEl) interimTranscriptEl.textContent = interim;
    if (voiceBtn) voiceBtn.classList.toggle("btn-danger", active);
    setWaveActive(active);
  }

  async function ensureMicPermission() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw { name: "UnsupportedBrowser" };
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    return stream;
  }

  async function startMediaRecorderFallback(stream) {
    if (typeof MediaRecorder === "undefined") {
      stream.getTracks().forEach((t) => t.stop());
      showVoiceNote("Voice recognition is not supported in this browser. Please use Google Chrome or Microsoft Edge.");
      return;
    }

    audioStream = stream;
    const chunks = [];
    mediaRecorder = new MediaRecorder(stream);
    isRecordingFallback = true;
    setListeningUi(true, "Recording audio... click Stop Mic when finished.");

    mediaRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data);
    };

    mediaRecorder.onstop = async () => {
      isRecordingFallback = false;
      setListeningUi(false);
      if (audioStream) {
        audioStream.getTracks().forEach((t) => t.stop());
        audioStream = null;
      }
      const blob = new Blob(chunks, { type: mediaRecorder.mimeType || "audio/webm" });
      if (blob.size < 400) {
        showVoiceNote("No speech detected in audio recording.");
        return;
      }
      const fd = new FormData();
      fd.append("audio", blob, "voice_query.webm");
      fd.append("language", langSelect ? langSelect.value : "en-US");

      try {
        showVoiceNote("Transcribing recorded audio...");
        const resp = await fetch("/assistant/transcribe/", {
          method: "POST",
          headers: { "X-CSRFToken": getCsrfToken() },
          body: fd,
        });
        const data = await resp.json();
        hideVoiceNote();
        if (!resp.ok || !data.transcript) {
          showVoiceNote(data.error || "Could not transcribe audio.");
          return;
        }
        input.value = data.transcript;
        form.dispatchEvent(new Event("submit"));
      } catch (_) {
        showVoiceNote("Network error while transcribing audio.");
      }
    };

    mediaRecorder.start();
  }

  function stopAnyListening() {
    if (activeRecognition) {
      try { activeRecognition.stop(); } catch (_) {}
      activeRecognition = null;
    }
    if (mediaRecorder && isRecordingFallback) {
      try { mediaRecorder.stop(); } catch (_) {}
    }
    if (audioStream && !isRecordingFallback) {
      audioStream.getTracks().forEach((t) => t.stop());
      audioStream = null;
    }
    setListeningUi(false);
  }

  if (stopMicBtn) {
    stopMicBtn.addEventListener("click", stopAnyListening);
  }

  if (voiceBtn) {
    voiceBtn.addEventListener("click", async () => {
      if (isRecordingFallback || activeRecognition) {
        stopAnyListening();
        return;
      }
      stopSpeaking();
      hideVoiceNote();

      let micStream = null;
      try {
        micStream = await ensureMicPermission();
      } catch (err) {
        const name = err?.name || "";
        if (name === "NotAllowedError" || name === "PermissionDeniedError") {
          showVoiceNote("Microphone permission denied. Allow microphone access in your browser site settings.");
        } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
          showVoiceNote("No microphone found. Please connect a microphone and try again.");
        } else {
          showVoiceNote("Microphone capture is unsupported here. Try Google Chrome or Microsoft Edge.");
        }
        return;
      }

      const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRecognition) {
        // Fallback to MediaRecorder -> Gemini transcription
        await startMediaRecorderFallback(micStream);
        return;
      }

      // Close permission probe stream so SpeechRecognition can hold the device cleanly
      micStream.getTracks().forEach((t) => t.stop());

      const recognition = new SpeechRecognition();
      activeRecognition = recognition;
      recognition.lang = langSelect ? langSelect.value : "en-US";
      recognition.interimResults = true;
      recognition.continuous = false;

      setListeningUi(true, "Speak now...");

      let gotFinal = false;
      recognition.onresult = (event) => {
        let interim = "";
        let finalStr = "";
        for (let i = 0; i < event.results.length; i++) {
          const piece = event.results[i][0].transcript;
          if (event.results[i].isFinal) finalStr += piece;
          else interim += piece;
        }
        if (interimTranscriptEl) interimTranscriptEl.textContent = finalStr || interim;
        input.value = (finalStr || interim).trim();
        if (finalStr.trim()) {
          gotFinal = true;
          activeRecognition = null;
          setListeningUi(false);
          form.dispatchEvent(new Event("submit"));
        }
      };

      recognition.onerror = async (ev) => {
        const code = ev?.error || "";
        activeRecognition = null;
        setListeningUi(false);
        if (code === "not-allowed" || code === "service-not-allowed") {
          showVoiceNote("Microphone permission was denied by the browser.");
        } else if (code === "audio-capture") {
          showVoiceNote("No microphone detected. Check your audio input device.");
        } else if (code === "no-speech") {
          showVoiceNote("No speech detected. Please tap the mic and speak clearly.");
        } else if (code === "network" || code === "aborted") {
          // Try MediaRecorder fallback when browser SpeechRecognition fails
          try {
            const fbStream = await ensureMicPermission();
            await startMediaRecorderFallback(fbStream);
          } catch (_) {
            showVoiceNote("Speech recognition unavailable. Use Chrome/Edge or type your question.");
          }
        } else {
          showVoiceNote(`Speech error (${code}). Please try again or use Chrome/Edge.`);
        }
      };

      recognition.onend = () => {
        activeRecognition = null;
        if (!gotFinal) setListeningUi(false);
      };

      try {
        recognition.start();
      } catch (_) {
        activeRecognition = null;
        setListeningUi(false);
        showVoiceNote("Could not start speech recognition. Please try Chrome or Edge.");
      }
    });
  }
})();
