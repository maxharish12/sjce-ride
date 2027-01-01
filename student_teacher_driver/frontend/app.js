"use strict";
const $ = (q, parent = document) => parent.querySelector(q),
  all = (q, parent = document) => [...parent.querySelectorAll(q)];
// Some in-app browsers expose Storage but throw on first access or write.
function availableStorage(name) {
  try {
    const storage = window[name];
    storage.setItem("ride-storage-test", "1");
    storage.removeItem("ride-storage-test");
    return storage;
  } catch {
    return null;
  }
}
const tabStorage = availableStorage("sessionStorage");
const devicePrefs = availableStorage("localStorage") || tabStorage || {
  getItem(key) { return this[key] ?? null; },
  setItem(key, value) { this[key] = value; },
};
function clearRideSession() {
  // Keep language preferences if they were saved in this tab.
  for (const key of ["token", "dir", "last", "manualWindow", "routeDay",
    "routes", "bus", "sharing", "push", "welcomeLanguage", "rideExpired"])
    store.removeItem(key);
}
const page = document.body.dataset.page,
  root = document.body.firstElementChild,
  store = tabStorage || { getItem: () => null, removeItem() {} },
  practice = store.token?.startsWith("trial.");
const url = (k) =>
  "/views/" +
  k.split("#")[0] +
  ".html" +
  (k.includes("#") ? "#" + k.split("#")[1] : "");
const go = (k) => location.assign(url(k));
const esc = (x) =>
  String(x ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
const fmt = (t) =>
  new Date(t * 1000).toLocaleTimeString("en-IN", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "Asia/Kolkata",
  });
const ic = (name) =>
  `<span class="material-symbols-outlined" aria-hidden="true">${name}</span>`;
const put = (el, x) => {
  el.textContent = x;
};
const bind = (el, fn) => {
  el.onclick = (e) => {
    e.preventDefault();
    guard(fn);
  };
};
const button = (label, cls = "action") =>
  `<button type="button" class="${cls}">${esc(label)}</button>`;
let D,
  T,
  U,
  stamp = 0,
  seq = 0,
  dir = store.dir === "home" ? "home" : "college",
  alertTimer,
  audioCtx,
  locked = false;
document.body.insertAdjacentHTML(
  "beforeend",
  '<dialog></dialog><div id="toast" role="status" hidden></div><div id="offline" role="alert" hidden>Connection lost · Last update only</div>',
);
const dlg = $("dialog");
function toast(msg) {
  const el = $("#toast");
  el.hidden = false;
  put(el, appLang() === "ta" ? tamilText(msg) : msg);
  clearTimeout(alertTimer);
  alertTimer = setTimeout(() => (el.hidden = true), 4600);
}
function modal(title, html) {
  dlg.innerHTML = `<div class="row" style="margin-bottom:16px"><h2>${esc(title)}</h2><button class="pill" aria-label="Close">${ic("close")}</button></div><div class="stack">${html}</div>`;
  bind($("button", dlg), () => dlg.close());
  translatePanel(dlg);
  if (!dlg.open) dlg.showModal();
}
function choices(title, items, fn) {
  modal(title, items.map((s) => button(s)).join(""));
  all(".action", dlg).forEach((b, i) =>
    bind(b, () => {
      dlg.close();
      return fn(items[i], i);
    }),
  );
}
async function guard(fn) {
  try {
    await fn();
  } catch (e) {
    if (dlg.open) dlg.close();
    toast(e.message);
    console.error(e);
  }
}
function serviceError() {
  return Object.assign(Error("Server unavailable. Check the connection and try again."), {
    retryable: true,
  });
}
async function api(action, data = {}) {
  let res, result, timer;
  try {
    const headers = {
      "Content-Type": "application/json",
    };
    if (store.token) headers.Authorization = "Bearer " + store.token;
    const controller = !window.rideNative && window.AbortController && new AbortController();
    if (controller) timer = setTimeout(() => controller.abort(), 15000);
    const payload = { direction: dir, ...data };
    res = window.rideNative
      ? await window.rideNative.post(action, headers, payload)
      : await fetch("/api/" + action, {
          method: "POST",
          credentials: "same-origin",
          headers,
          body: JSON.stringify(payload),
          signal: controller ? controller.signal : undefined,
        });
    if (res.headers.get("Content-Type")?.includes("application/json")) {
      result = await res.json().catch(() => null);
    }
  } catch {
    throw serviceError();
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    if (res.status === 401 && store.token && page !== "login" && page !== "register") {
      stopGpsWatch();
      clearRideSession();
      store.rideExpired = "1";
      location.replace("/");
      throw Object.assign(Error("Session expired."), { redirecting: true });
    }
    const error = Error(typeof result?.error === "string" ? result.error : "Please try again.");
    if (action === "login" && Number.isInteger(result?.attemptsLeft)) {
      error.attemptsLeft = result.attemptsLeft;
      error.retryAfterSeconds = result.retryAfterSeconds;
    }
    error.retryable = res.status >= 500;
    throw error;
  }
  if (!result || typeof result !== "object" || Array.isArray(result)) throw serviceError();
  if (["signup-complete", "login"].includes(action) && (typeof result.token !== "string" || !result.token)) throw serviceError();
  if (action === "state" && !result.user?.role) throw serviceError();
  return result;
}
function stopGpsWatch() {
  if (typeof gpsWatch !== "undefined" && gpsWatch !== null) {
    if (window.rideNative) {
      const handle = gpsWatch;
      Promise.resolve(handle)
        .then((id) => window.rideNative.stop(id))
        .catch(() => toast("Check GPS permissions."));
    } else navigator.geolocation?.clearWatch(gpsWatch);
    gpsWatch = null;
  }
}
window.addEventListener("pagehide", stopGpsWatch);
async function signout() {
  try {
    if (store.token) await api("logout");
  } catch {
    // Still wipe client state even if the session was already revoked or offline.
  } finally {
    stopGpsWatch();
    window.speechSynthesis?.cancel?.();
    clearRideSession();
    location.replace("/");
  }
}
function loginFeedback(error) {
  const count = error.attemptsLeft;
  const minutes = Math.ceil(error.retryAfterSeconds / 60);
  if (count === 0) return trLang(error.message,
    `முயற்சிகள் முடிந்துவிட்டன. ${minutes} நிமிடங்களுக்குப் பிறகு மீண்டும் முயலவும்.`,
    `कोई प्रयास शेष नहीं है। ${minutes} मिनट बाद फिर कोशिश करें।`);
  return trLang(error.message,
    `உள்நுழைவு விவரங்களைச் சரிபார்க்கவும். மீதமுள்ள முயற்சிகள்: ${count}.`,
    `लॉगिन विवरण जाँचें। शेष प्रयास: ${count}।`);
}

async function login() {
  const registrationButtons = [], feedbackRenderers = [];
  const roles = ["student", "teacher", "driver"];
  let role = "student";
  const driver = $("#panel-driver"),
    reg = $("#driver-form-view");
  reg.remove();
  $("#driver-pending-view").remove();
  driver.innerHTML = $("#panel-teacher")
    .innerHTML.replace(/teacher-/g, "driver-")
    .replace("Teacher Sign In", "Driver Sign In")
    .replace("Teacher ID", "Phone number")
    .replace("Enter your teacher ID", "Enter your phone number")
    .replace("Faculty Portal", "Driver Portal");
  const select = (i) => {
    role = roles[i];
    $("#signup-link").href = url("register") + "?role=" + role;
    $("#role-slider").style.transform = `translateX(${i * 100}%)`;
    roles.forEach((r, j) => {
      $("#panel-" + r).hidden = i !== j;
      const b = $("#tab-" + r);
      b.setAttribute("aria-selected", i === j);
      b.style.color = i === j ? "white" : "#171717";
    });
  };
  const footer = $("footer");
  footer.style.flexWrap = "wrap";
  footer.innerHTML = `<a class="pill" href="${window.rideNative?.office || "/admin"}">Admin</a><span class="small">SJCE Ride · Transport services</span>`;
  $("#ride-preferences").onclick = async () => {
    await welcome();
    feedbackRenderers.forEach(renderFeedback => renderFeedback());
    translatePanel(document.body);
    $("#ride-preferences").focus();
  };
  roles.forEach((r, i) => {
    bind($("#tab-" + r), () => select(i));
    const panel = $("#panel-" + r),
      form = $("form", panel),
      [id, pw] = all("input", form),
      btns = all("button", form);
    id.required = pw.required = true;
    id.autocomplete = "username";
    pw.autocomplete = "current-password";
    if (i === 2) id.type = "tel";
    bind(btns[0], () =>
      modal(
        "Password help",
        '<p class="small">Contact the college transport office to verify your identity and request a password reset.</p>',
      ),
    );
    bind(btns[1], () => {
      pw.type = pw.type === "password" ? "text" : "password";
      put(
        $("span", btns[1]),
        pw.type === "password" ? "visibility" : "visibility_off",
      );
    });
    if (i) {
      btns[3].hidden = true;
      registrationButtons.push(btns[3]);
      bind(btns[3], () => register(r, reg.cloneNode(true)));
    }
    const submit = $('button[type="submit"]', form);
    const feedback = document.createElement("p");
    feedback.id = r + "-login-error";
    feedback.className = "login-feedback";
    feedback.setAttribute("role", "alert");
    feedback.setAttribute("translate", "no");
    submit.before(feedback);
    pw.setAttribute("aria-describedby", feedback.id);
    let failure;
    const showFeedback = error => {
      failure = error;
      put(feedback, error ? loginFeedback(error) : "");
    };
    id.addEventListener("input", () => showFeedback(null));
    feedbackRenderers.push(() => showFeedback(failure));
    form.onsubmit = (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      if (!tabStorage) return toast("Allow site storage or open this link in your browser to sign in.");
      submit.disabled = true;
      unlock();
      const submittedId = id.value;
      showFeedback(null);
      guard(async () => {
        let data;
        try {
          data = await api("login", { role: r, id: submittedId, password: pw.value });
        } catch (error) {
          if (!Number.isInteger(error.attemptsLeft)) throw error;
          if (id.value === submittedId) showFeedback(error);
          return;
        }
        const langKey = "ride-lang-" + submittedId.trim().toUpperCase();
        const choice = store.welcomeLanguage || devicePrefs.getItem(langKey) ||
          devicePrefs.getItem("ride-welcome") || data.language;
        if (LANG_ORDER.includes(choice)) {
          devicePrefs.lang = choice;
          devicePrefs.setItem(langKey, choice);
        }
        clearRideSession();
        store.token = data.token;
        location.replace(url(r === "driver" ? "driver" : "home"));
      }).finally(() => { submit.disabled = false; });
    };
  });
  select(Math.max(0, roles.indexOf(new URLSearchParams(location.search).get("role"))));
  // Optional registration settings must never block sign-in.
  api("config").then(config => {
    if (config.registration === true)
      registrationButtons.forEach(button => { button.hidden = false; });
  }).catch(() => { /* Leave optional registration disabled. */ });
  if (store.rideExpired) {
    store.removeItem("rideExpired");
    toast("Your session expired. Please sign in again.");
  }
  if (store.getItem("ride-activated") === "1") {
    store.removeItem("ride-activated");
    toast("Account activated. Sign in with your new password.");
  }
  window.addEventListener("hashchange", checkActivation);
  checkActivation();
}
function checkActivation() {
  const invitation = location.hash.match(/^#activate=([A-Za-z0-9_-]{43})$/);
  if (invitation) {
    history.replaceState(null, "", location.pathname);
    activate(invitation[1]);
  }
}

function activate(token) {
  modal(
    "Activate your account",
    `<form class="stack">
    <label>New password<input type="password" class="field" name="password" required minlength="15" maxlength="128" autocomplete="new-password" placeholder="At least 15 characters"></label>
    <label>Confirm password<input type="password" class="field" name="confirm" required autocomplete="new-password"></label>
    <p class="small" role="alert"></p>
    <button type="submit" class="action dark">Activate account</button>
  </form>`,
  );
  const form = $("form", dlg);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const { password, confirm } = Object.fromEntries(new FormData(form));
    const status = $("p", form);
    if (password !== confirm) return put(status, "Passwords must match.");
    const submit = $("button", form);
    submit.disabled = true;
    try {
      await api("activate", { token, password });
      dlg.close();
      form.reset();
      toast("Account activated. Sign in with your new password.");
    } catch (e) {
      put(status, e.message);
    } finally {
      submit.disabled = false;
    }
  };
}
function register(role, reg) {
  modal(
    role === "teacher" ? "Teacher registration" : "Driver registration",
    '<div id="signup"></div>',
  );
  $("#signup").append(reg);
  reg.firstElementChild.remove();
  const form = $("form", reg),
    [name, id, email, pw, verify, code] = all("input", form);
  all("input", form).forEach((i) => (i.required = true));
  pw.minLength = 15;
  pw.placeholder = "15+ characters";
  id.placeholder = "10 digits";
  if (role === "teacher") {
    put(id.previousElementSibling, "Teacher ID");
    id.type = "text";
    id.inputMode = "text";
    id.placeholder = "Enter your teacher ID";
  }
  const status = document.createElement("p");
  status.className = "small";
  form.append(status);
  $("button", form).onclick = async () => {
    try {
      put(status, (await api("otp", { role, email: email.value })).message);
    } catch (e) {
      put(status, e.message);
    }
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (pw.value !== verify.value) return put(status, "Passwords must match.");
    try {
      const r = await api("register", {
        role,
        email: email.value,
        id: id.value,
        password: pw.value,
        name: name.value,
        code: code.value,
      });
      modal("Approval pending", esc(r.message));
    } catch (e) {
      put(status, e.message);
    }
  };
}
// Keep the login URL, role and activation fragment intact during first-run setup.
function welcome() {
  const panel = $("#welcome"), enable = $("#enable-location"), skip = $("#skip-location");
  const radios = all('input[name="welcome-language"]', panel);
  let language = appLang();
  const copy = (en, ta, hi) => trLang(en, ta, hi, language);
  function paint() {
    panel.lang = language;
    put($("#welcome-title"), copy("Welcome to SJCE Ride", "வரவேற்கிறோம்!", "SJCE Ride में आपका स्वागत है"));
    put($("#language-label"), copy("Choose your language", "உங்கள் மொழியைத் தேர்வு செய்யவும்", "अपनी भाषा चुनें"));
    put($("#driver-voice"), copy("Driver directions and voice alerts", "ஓட்டுநர் குரல் அறிவிப்புகள்", "चालक के निर्देश और आवाज़ अलर्ट"));
    put($("#gps-title"), copy("Use GPS?", "GPS பயன்படுத்த வேண்டுமா?", "GPS चालू करें?"));
    put($("#gps-hint"), copy(
      "See your location on the map. You can track your bus without GPS. Drivers share location only during trips.",
      "உங்கள் இருப்பிடத்தை வரைபடத்தில் காணலாம். பேருந்தைக் காண GPS தேவையில்லை. ஓட்டுநர் இருப்பிடம் பயணத்தில் மட்டும் பகிரப்படும்.",
      "नक्शे पर अपनी जगह देखें। बिना GPS भी बस देख सकते हैं। चालक केवल यात्रा के दौरान लोकेशन साझा करते हैं।"
    ));
    put($("#gps-label"), copy("Enable GPS & continue", "GPS இயக்கித் தொடரவும்", "GPS चालू करके आगे बढ़ें"));
    put(skip, copy("Continue without GPS", "GPS இல்லாமல் தொடரவும்", "बिना GPS आगे बढ़ें"));
  }
  for (const input of radios) {
    input.checked = input.value === language;
    input.onchange = () => {
      language = input.value;
      paint();
    };
  }
  paint();
  panel.hidden = false;
  root.classList.add("welcome-mode");
  document.body.classList.remove("loading");
  window.scrollTo(0, 0);
  $("#welcome-title").focus({preventScroll:true});
  return new Promise(resolve => {
    let done = false;
    function finish(allowed, unavailable = false) {
      // A slow or dismissed permission prompt may resolve after Skip.
      if (done) return;
      done = true;
      devicePrefs.lang = language;
      devicePrefs.setItem("ride-welcome", language);
      store.welcomeLanguage = language;
      devicePrefs.locate = allowed ? "1" : "0";
      document.documentElement.lang = language;
      panel.hidden = true;
      root.classList.remove("welcome-mode");
      enable.disabled = false;
      put($("#gps-status"), "");
      window.scrollTo(0, 0);
      if (unavailable) toast(copy(
        "GPS unavailable. You can still sign in.",
        "GPS கிடைக்கவில்லை. நீங்கள் உள்நுழையலாம்.",
        "GPS उपलब्ध नहीं है। आप फिर भी साइन इन कर सकते हैं।"
      ));
      resolve();
    }
    skip.onclick = () => finish(false);
    enable.onclick = () => {
      enable.disabled = true;
      put($("#gps-status"), copy("Waiting for location access…", "இருப்பிட அனுமதிக்காகக் காத்திருக்கிறது…", "लोकेशन की अनुमति की प्रतीक्षा है…"));
      const failed = () => finish(false, true);
      try {
        if (!navigator.geolocation) return failed();
        navigator.geolocation.getCurrentPosition(() => finish(true), failed,
          {timeout: 10000, maximumAge: 60000});
      } catch {
        failed();
      }
    };
  });
}
function unlock() {
  try {
    if (!audioCtx) audioCtx = new AudioContext();
    audioCtx.resume();
  } catch {}
}
function chime() {
  unlock();
  if (D.prefs.vibrate && navigator.userActivation?.hasBeenActive)
    navigator.vibrate?.([180, 90, 180]);
  if (!audioCtx) return;
  const osc = audioCtx.createOscillator(),
    volume = audioCtx.createGain();
  osc.frequency.value = 880;
  volume.gain.value = 0.13;
  osc.connect(volume).connect(audioCtx.destination);
  osc.start();
  osc.stop(audioCtx.currentTime + 0.55);
}
const LANG_ORDER = ["en", "ta", "hi"];
const LANG_META = {
  en: { name: "English", code: "en-IN", nextLabel: "தமிழ்" },
  ta: { name: "தமிழ்", code: "ta-IN", nextLabel: "हिन्दी" },
  hi: { name: "हिन्दी", code: "hi-IN", nextLabel: "English" },
};
const appLang = () =>
  LANG_ORDER.includes(devicePrefs.lang) ? devicePrefs.lang : "en";
const trLang = (en, ta, hi, lang = appLang()) =>
  lang === "ta" ? ta : lang === "hi" ? (hi ?? en) : en;
const riderTamil = (en, ta) => appLang() === "ta" ? ta : en;
const nextAppLang = () =>
  LANG_ORDER[(LANG_ORDER.indexOf(appLang()) + 1) % LANG_ORDER.length];
const voiceEnabledMsg = (lang = appLang()) =>
  trLang(
    "Voice alerts enabled",
    "குரல் அறிவிப்பு இயக்கப்பட்டது",
    "आवाज़ अलर्ट चालू कर दिया गया है।",
    lang,
  );
function cycleLanguage(announce = false) {
  const next = nextAppLang();
  devicePrefs.lang = next;
  devicePrefs.setItem("ride-lang-" + U.id, next);
  document.documentElement.lang = next;
  if (announce && devicePrefs.voice !== "off")
    speak(
      trLang(
        "Voice alerts switched to English.",
        "குரல் அறிவிப்பு தமிழுக்கு மாற்றப்பட்டது.",
        "आवाज़ अलर्ट हिन्दी में बदल दिया गया है।",
        next,
      ),
    );
  render();
}
const STOP_LOCAL = {
  ta: {
    Tambaram: "தாம்பரம்",
    Medavakkam: "மேடவாக்கம்",
    Perumbakkam: "பெரும்பாக்கம்",
    Sholinganallur: "சோழிங்கநல்லூர்",
    Velachery: "வேளச்சேரி",
    Pallikaranai: "பள்ளிக்கரணை",
    Sithalapakkam: "சித்தலப்பாக்கம்",
    "SJCE Campus": "எஸ்.ஜே.சி.இ வளாகம்",
  },
  hi: {
    Tambaram: "तांबरम",
    Medavakkam: "मेडवाक्कम",
    Perumbakkam: "पेरुम्बाक्कम",
    Sholinganallur: "शोलिंगनल्लूर",
    Velachery: "वेलाचेरी",
    Pallikaranai: "पल्लीकरणई",
    Sithalapakkam: "सित्तलपाक्कम",
    "SJCE Campus": "एस.जे.सी.ई परिसर",
  },
};
const localStop = (stop, lang = appLang()) => STOP_LOCAL[lang]?.[stop] || stop;
const waitText = (n, atStop, lang = appLang()) => {
  if (lang === "ta")
    return atStop
      ? n === 1
        ? "ஒரு பயணி ஏறுவதற்காக காத்திருக்கவும்."
        : n + " பயணிகள் ஏறுவதற்காக காத்திருக்கின்றனர். தயவுசெய்து காத்திருக்கவும்."
      : n === 1
        ? "ஒரு பயணி காத்திருக்கிறார்."
        : n + " பயணிகள் காத்திருக்கின்றனர்.";
  if (lang === "hi")
    return atStop
      ? n === 1
        ? "कृपया एक यात्री के चढ़ने तक इंतजार करें।"
        : "कृपया " + n + " यात्रियों के चढ़ने तक इंतजार करें।"
      : n === 1
        ? "एक यात्री इंतजार कर रहा है।"
        : n + " यात्री इंतजार कर रहे हैं।";
  return atStop
    ? "Wait for " + n + " passenger" + (n === 1 ? "." : "s.")
    : n + " passenger" + (n === 1 ? "" : "s") + " waiting.";
};
function driverAlertSpeech(body) {
  const lang = appLang();
  if (lang === "en") return body;
  const req = body.match(/^Wait at (.+?) • (\d+) requested pickup\.$/);
  if (req) {
    const stop = localStop(req[1], lang),
      n = Number(req[2]);
    return trLang(
      body,
      stop + " நிறுத்தத்தில் " + waitText(n, false, "ta"),
      stop + " स्टॉप पर " + waitText(n, false, "hi"),
      lang,
    );
  }
  const arr = body.match(/^Wait at (.+?) for (\d+) passengers?\.$/);
  if (arr) {
    const stop = localStop(arr[1], lang),
      n = Number(arr[2]);
    return trLang(
      body,
      stop + " நிறுத்தத்தை அடைந்துவிட்டோம். " + waitText(n, true, "ta"),
      "हम " + stop + " स्टॉप पर पहुंच गए हैं। " + waitText(n, true, "hi"),
      lang,
    );
  }
  const none = body.match(/^(.+?) • No pending pickups\.$/);
  if (none) {
    const stop = localStop(none[1], lang);
    return trLang(
      body,
      stop + " நிறுத்தத்தில் இப்போது காத்திருக்கும் பயணிகள் இல்லை.",
      stop + " स्टॉप पर अभी कोई यात्री इंतजार नहीं कर रहा है।",
      lang,
    );
  }
  const boarded = body.match(/^(.+?) • Boarding confirmed$/);
  if (boarded) {
    const stop = localStop(boarded[1], lang);
    return trLang(
      body,
      stop + " நிறுத்தத்தில் பயணிகள் அனைவரும் ஏறிவிட்டனர்.",
      stop + " स्टॉप पर सभी यात्री चढ़ गए हैं।",
      lang,
    );
  }
  const departed = body.match(/^(.+?) • Departed$/);
  if (departed) {
    const stop = localStop(departed[1], lang);
    return trLang(
      body,
      stop + " நிறுத்தத்திலிருந்து புறப்படுகிறோம்.",
      stop + " स्टॉप से प्रस्थान कर रहे हैं।",
      lang,
    );
  }
  const skipped = body.match(/^(.+?) • Skipped • /);
  if (skipped) {
    const stop = localStop(skipped[1], lang);
    return trLang(
      body,
      stop + " நிறுத்தம் தவிர்க்கப்பட்டது.",
      stop + " स्टॉप छोड़ा गया।",
      lang,
    );
  }
  const closed = body.match(/^Pickup window closed at (.+?)\.$/);
  if (closed) {
    const stop = localStop(closed[1], lang);
    return trLang(
      body,
      stop + " நிறுத்தத்திற்கான காத்திருப்பு நேரம் முடிந்தது.",
      stop + " स्टॉप पर इंतजार का समय समाप्त हो गया है।",
      lang,
    );
  }
  return body;
}
function pickSpeechVoice(langCode) {
  const synth = window.speechSynthesis;
  if (!synth?.getVoices) return null;
  const voices = synth.getVoices();
  if (!voices.length) return null;
  const target = langCode.toLowerCase();
  const prefix = target.split("-")[0];
  const score = (v) => {
    const vl = (v.lang || "").toLowerCase();
    const exact = vl === target ? 4 : vl.startsWith(prefix) ? 2 : 0;
    if (!exact) return 0;
    return exact + (v.localService ? 1 : 0) + (v.default ? 0.5 : 0);
  };
  return (
    voices
      .map((v) => [score(v), v])
      .filter(([s]) => s > 0)
      .sort((a, b) => b[0] - a[0])[0]?.[1] || null
  );
}
if (window.speechSynthesis?.addEventListener) {
  window.speechSynthesis.getVoices();
  window.speechSynthesis.addEventListener("voiceschanged", () =>
    window.speechSynthesis.getVoices(),
  );
}
function speak(text) {
  if (!window.speechSynthesis) return;
  const targetLang = LANG_META[appLang()].code;
  const utterance = new SpeechSynthesisUtterance(text);
  const chosen = pickSpeechVoice(targetLang);
  if (chosen) utterance.voice = chosen;
  utterance.lang = chosen?.lang || targetLang;
  if (targetLang !== "en-IN") utterance.rate = 0.95;
  speechSynthesis.cancel();
  speechSynthesis.speak(utterance);
}
function messageText(m) {
  if (appLang() !== "ta") return m.body;
  return tamilText(m.kind === "pickup" && U.role === "driver" ? driverAlertSpeech(m.body) : m.body);
}
function notifications() {
  const html = D.messages
    .map(
      (m) =>
        `<div class="panel ${m.seen ? "" : "mint"}"><b>${esc(messageText(m))}</b><div class="small">${new Date(m.created * 1000).toLocaleString("en-IN")}</div></div>`,
    )
    .join("");
  modal("Notifications", html || "No notifications yet.");
  if (D.messages.length) return update("read", { last: D.messages[0].id });
}
function bell(b) {
  b.setAttribute("aria-label", "Notifications");
  bind(b, notifications);
  if (b.children[1]) b.children[1].hidden = !D.messages.some((m) => !m.seen);
}
function handleMessages() {
  const newest = D.messages[0]?.id || 0;
  if (newest > Number(store.last || 0)) {
    const recent = D.messages.filter(
      (m) =>
        !m.seen && m.id > Number(store.last || 0) && D.now - m.created < 120,
    );
    const alert =
      recent.find((m) => m.kind === "incident" || m.kind === "alarm") ||
      recent[0];
    if (alert) {
      toast(messageText(alert));
      if (alert.kind === "alarm" || alert.kind === "incident") chime();
      if (
        U.role === "driver" &&
        alert.kind === "pickup" &&
        devicePrefs.voice !== "off"
      )
        speak(driverAlertSpeech(alert.body));
    }
    store.last = newest;
  }
}
async function update(action = "state", fields = {}) {
  if (locked && action === "state") return;
  if (locked && action !== "state")
    throw Error("Please wait for the last update.");
  const n = ++seq;
  locked = action !== "state";
  try {
    // Manual choices last until the next timetable window. Never move an active trip
    // or an open pickup confirmation to a different journey mid-action.
    const canSwitch = ["home", "driver"].includes(page) && !dlg.open;
    const result = await api(action, {
      trip: T?.id, idx: T?.idx,
      autoDirection: action === "state" && canSwitch,
      manualWindow: store.manualWindow,
      ...fields,
    });
    if (n !== seq) return;
    $("#offline").hidden = true;
    const period = result.day + "/" + result.suggestedDirection;
    if (store.manualWindow !== period) delete store.manualWindow;
    const next = result.user.role === "driver" && result.trip ? result.trip.direction : result.direction;
    if (dir !== next || (store.routeDay && store.routeDay !== result.day)) {
      store.routes = "[]";
      selected = [];
    }
    store.routeDay = result.day;
    dir = store.dir = next;
    D = result;
    T = D.trip;
    U = D.user;
    stamp = Date.now();
    render();
    handleMessages();
  } finally {
    if (n === seq) locked = false;
  }
}
function report() {
  const driver = U.role === "driver";
  const options = driver
    ? [
        "Breakdown",
        "Tyre puncture",
        "Accident",
        "Medical emergency",
        "Delay",
        "Road blocked",
        "Overcrowding",
      ]
    : ["Pickup issue", "Safety", "Overcrowding", "Other"];
  modal(
    driver ? "Emergency & delay" : "Contact transport",
    `<form class="stack"><select class="field" aria-label="Category">${options.map((s) => '<option value="' + esc(s) + '">' + esc(s) + '</option>' ).join("")}</select>${driver ? '<label hidden id="delay-time">Estimated delay in minutes (optional)<input type="number" min="1" max="720" class="field" placeholder="Minutes"></label>' : ""}<textarea required maxlength="1200" rows="4" class="field" aria-label="Details" placeholder="Describe the issue"></textarea>
 <p class="small">${practice ? riderTamil("Test report only. The transport office will not receive it.", "சோதனை மட்டும். அலுவலகத்திற்கு அனுப்பப்படாது.") : riderTamil("For the transport office.", "போக்குவரத்து அலுவலகத்திற்கான புகார்.")} ${driver ? riderTamil("This also alerts riders on your active trip. ", "பயணிகளுக்கும் அறிவிக்கப்படும். ") : ""}${riderTamil("For urgent help, contact emergency services directly.", "அவசர உதவிக்கு அவசர சேவைகளை நேரடியாக அழைக்கவும்.")}</p><button type="submit" class="action dark">Submit report</button></form>${D.office ? '<a class="action" href="tel:' + esc(D.office) + '">Call transport office</a>' : ""}`,
  );
  if (driver)
    $("select", dlg).onchange = (e) => {
      const show = e.target.value === "Delay";
      $("#delay-time").hidden = !show;
      $("#delay-time input").disabled = !show;
    };
  $("form", dlg).onsubmit = (e) => {
    e.preventDefault();
    guard(async () => {
      $("button[type=submit]", dlg).disabled = true;
      const r = await api("report", {
        minutes: Number($("#delay-time input")?.value) || null,
        kind: $("select", dlg).value,
        details: $("textarea", dlg).value,
      });
      modal(
        "Report #" + r.id,
        practice
          ? "Saved in the test trip only."
          : "Your report has been submitted to the transport office.",
      );
      await update();
    });
  };
}

let map,
  routeLayer,
  gpsExpiry,
  followBus = false,
  marker,
  routeKey = "",
  boardingAnnouncement = null,
  bounds,
  path,
  ready = false;
const statusGPS = () =>
  T?.fresh
    ? "Live GPS · " + Math.max(0, Math.round(D.now - T.fixAt)) + "s ago"
    : T?.gps
      ? "Last GPS · " + fmt(T.fixAt || T.gps)
      : T && !["ended", "complete"].includes(T.phase) ? riderTamil("Waiting for GPS", "GPS காத்திருப்பு") : riderTamil("Scheduled route", "திட்டமிட்ட பயணம்");
function draw(host, stops, padding = [35, 54]) {
  if (!map) {
    const div = document.createElement("div");
    div.className = "mapwrap";
    div.innerHTML = "<div></div>";
    host.prepend(div);
    map = L.map(div.firstChild, {
      zoomControl: false,
      scrollWheelZoom: false,
      zoomSnap: 0.1,
    });
    RideMap.addBasemap(map, RideMap.streetsEnabled(D.tiles));
    if (U.role !== "driver" && devicePrefs.locate === "1")
      navigator.geolocation?.getCurrentPosition((p) =>
        L.circleMarker([p.coords.latitude, p.coords.longitude], {
          color: "blue",
          radius: 6,
        })
          .addTo(map)
          .bindTooltip("You"),
      );
    map.on("dragstart", () => followBus = false);
    routeLayer = L.layerGroup().addTo(map);
  }
  if (page === "home" && !$("#tiles")) {
    host.insertAdjacentHTML(
      "beforeend",
      button(
        RideMap.streetsEnabled(D.tiles) ? "Local map" : "Online map",
        "pill maptype",
      ),
    );
    const tiles = $(".maptype");
    tiles.id = "tiles";
    bind(tiles, () => {
      devicePrefs.mapTiles = RideMap.streetsEnabled(D.tiles) ? "no" : "yes";
      location.reload();
    });
  }
  const pts = stops.map((s) => D.points[s]);
  const key = JSON.stringify([stops, pts, U.stop, !!T?.fresh, D.timetable]);
  if (routeKey !== key) {
    routeKey = key;
    routeLayer.clearLayers();
    const road = RideMap.drawRoad(
      routeLayer,
      pts,
      U.role === "driver" ? "#1967d2" : "#1a73e8",
      6,
      { borderColor: U.role === "driver" ? "#0d47a1" : "#174ea6" },
    );
    bounds = L.latLngBounds([...road.line, ...road.stops]);
    map.fitBounds(bounds, {
      padding,
      maxZoom: 15,
      animate: false,
      ...(page === "live"
        ? { paddingTopLeft: [42, 180], paddingBottomRight: [42, 95] }
        : {}),
    });
    road.stops.forEach((p, i) => {
      const scheduled = D.timetable?.[stops[i]];
      const mine = stops[i] === U.stop,
        origin = i === 0,
        dest = i === pts.length - 1,
        selected = mine || origin || dest;
      L.circleMarker(p, {
        radius: mine ? 9 : dest ? 8 : origin ? 7 : 5.5,
        fillColor: mine ? "#fbbc04" : dest ? "#ea4335" : "#ffffff",
        fillOpacity: 1,
        color: mine
          ? "#202124"
          : dest
            ? "#ffffff"
            : origin
              ? "#188038"
              : "#174ea6",
        weight: dest ? 2.5 : 3,
      })
        .addTo(routeLayer)
        .bindTooltip(esc(stops[i]) + (scheduled ? " · " + esc(scheduled) : ""), {
          permanent: !T?.fresh && selected,
          direction: origin ? "bottom" : "top",
          offset: [0, origin ? 8 : -8],
          className: mine ? "mine" : "",
        });
    });
  }
  clearTimeout(gpsExpiry);
  if (T?.fresh && T.gps && !["ended", "complete"].includes(T.phase)) {
    const pos = [T.lat, T.lon];
    // Drop the marker even when polling stalls or the connection goes offline.
    gpsExpiry = setTimeout(() => {
      T.fresh = false;
      marker?.remove();
      marker = null;
      render();
    }, Math.max(0, (45 + T.fixAt - D.now) * 1000 - (Date.now() - stamp)));
    if (followBus) map.panTo(pos, {animate:false});
    else if (!marker || !map.getBounds().contains(pos))
      map.fitBounds(
        L.latLngBounds([bounds.getSouthWest(), bounds.getNorthEast(), pos]),
        { padding, animate: false },
      );
    if (!marker)
      marker = L.marker(pos, {
        pane: "vehicles",
        title: "Bus " + T.bus + " · Live GPS",
        icon: L.divIcon({
          className: "busicon",
          html: ic("directions_bus"),
          iconSize: [34, 34],
        }),
      }).addTo(map);
    marker.setLatLng(pos);
  } else if (marker) {
    marker.remove();
    marker = null;
  }
}
function center() {
  map.invalidateSize();
  followBus = !!T?.fresh && T.phase !== "ended";
  if (followBus) map.setView([T.lat, T.lon], 15);
  else map.fitBounds(bounds, { padding: [36, 55] });
}
function nav() {
  rideNav();
  if (["home", "hold"].includes(page)) {
    const hdr = $("header");
    bell($("button", hdr));
    const avatar = $("img", hdr);
    if (avatar)
      avatar.outerHTML = `<div class="letter">${esc(U.name[0])}</div>`;
    const lines = all("div>div>span", hdr);
    put(
      lines[0],
      U.role === "teacher"
        ? riderTamil("Faculty portal", "ஆசிரியர் பகுதி")
        : dir === "college"
          ? riderTamil("Morning pickup", "காலைப் பயணம்")
          : riderTamil("Journey home", "வீடு திரும்பும் பயணம்"),
    );
    put(lines[1], U.name);
  }
}
function rider() {
  nav();
  path = T?.path || D.plan;
  const j = path.indexOf(U.stop),
    target = dir === "home" && D.hold?.status !== "boarded" && (!T || T.idx === 0) ? path.indexOf(D.boarding) : j,
    n = T ? target - T.idx : null,
    bus = T ? riderTamil("Bus ", "பேருந்து ") + T.bus : riderTamil("Route ", "வழித்தடம் ") + U.route,
    eta = T?.eta[target];
  const pickupIndex = path.indexOf(D.boarding);
  const remaining = T ? pickupIndex - T.idx : null;
  const closed =
    D.service.closed ||
    (T &&
      (remaining < 0 ||
        ["ended", "complete"].includes(T.phase) ||
        (!remaining && T.phase === "waiting")));
  const status = D.hold?.status,
    held = status === "waiting",
    disabled = closed || status === "boarded" || T?.capacity === "Full";
  const away = !T
    ? riderTamil("Awaiting driver", "ஓட்டுநருக்காகக் காத்திருக்கிறது")
    : T.phase === "ended"
      ? "Trip ended"
      : n < 0
        ? "Stop passed"
        : T.phase === "complete"
          ? "Trip complete"
          : n === 0
            ? T.phase === "waiting"
              ? "At your stop"
              : "Next stop"
            : n + " stop" + (n === 1 ? "" : "s") + " away";
  const label =
    {
      waiting: "View pickup request",
      skipped: "Not travelling · Change",
      boarded: "Boarded",
      expired: "Pickup closed",
      missed: "Stop skipped",
    }[status] || riderTamil("Hold My Place", "எனக்காகக் காத்திருங்கள்");
  const result = eta != null ? (eta === 0 ? "Here" : eta + " min") : "—";
  const time =
    eta != null
      ? riderTamil("Est. ","சுமார் ") + fmt(D.now + 60 * eta)
      : T?.phase === "ended"
        ? "Ended " + fmt(T.ended)
        : "Slot " + D.slots[dir];
  const pickup = (status) => update("pickup", { status, stop: D.boarding });
  const pref = D.prefs,
    save = () => update("prefs", { prefs: pref });
  if (page === "home") {
    const tamil = appLang() === "ta";
    const host = $("header+section");
    if (!ready) {
      $("svg", host).remove();
      const [wide, focus] = all("button", host);
      bind(wide, () => {
        host.classList.toggle("mapwide");
        setTimeout(center, 50);
      });
      bind(focus, center);
      $("header>div").onclick = () => go("profile");
      $("main").children[0].insertAdjacentHTML(
        "afterend",
        '<div id="trip-choice" class="row"><span class="small"></span>' +
          button("", "pill") +
          "</div>",
      );
    }
    const routesLink = $("#bus-routes");
    routesLink.href = "/views/timetable.html?route=" + encodeURIComponent(U.route);
    put($("b", routesLink), riderTamil("Bus routes", "வழித்தடங்கள்"));
    draw(host, path);
    put($(".mapwrap+div span:last-child", host), statusGPS());
    $(".mapwrap+div span:first-child", host).style.background = T?.fresh
      ? "#16a34a"
      : "#dc9f1b";
    put(
      $("#trip-choice span"),
      dir === "college" ? riderTamil("Towards college", "கல்லூரிக்கு") : riderTamil("Towards home", "வீட்டிற்கு"),
    );
    put(
      $("#trip-choice button"),
      dir === "college" ? riderTamil("Switch to home trip", "வீட்டுப் பயணம்") : riderTamil("Switch to college trip", "கல்லூரிப் பயணம்"),
    );
    bind($("#trip-choice button"), () => {
      store.manualWindow = D.day + "/" + D.suggestedDirection;
      store.dir = dir === "college" ? "home" : "college";
      location.reload();
    });
    const [summary, , assigned, timeline] = all("main>section");
    const info = summary.children[0],
      low = summary.children[1];
    $("img", info).alt = bus;
    put($("h1", info), !T && D.parking?.bus ? riderTamil("Bus ", "பேருந்து ") + D.parking.bus : bus);
    put(
      $("h1+span", info),
      T || D.parking?.bus ? riderTamil("Route ", "வழித்தடம் ") + U.route : riderTamil("Scheduled", "திட்டமிட்டது"),
    );
    const right = info.lastElementChild.children;
    put(
      right[0],
      T
        ? T.fresh
          ? "Estimated arrival"
          : "Route estimate"
        : D.timetable?.[U.stop] ? riderTamil("Pickup · IST", "ஏறும் நேரம்") : riderTamil("Scheduled start", "புறப்படும் நேரம்"),
    );
    put(right[1], D.service.closed ? "—" : T ? result : D.timetable?.[U.stop] || D.slots[dir] || "—");
    put(right[2], D.service.closed ? "No service" : away);
    put(low.children[0].lastElementChild, tamil ? localStop(path[target]) : path[target]);
    put(
      low.children[1].lastElementChild,
      D.service.closed ? "—" : T ? time : riderTamil("ETA pending","நேரம் நிலுவையில்"),
    );
    put(
      low.lastElementChild.lastElementChild,
      D.service.closed
        ? "Closed"
        : T && ["complete", "ended"].includes(T.phase)
          ? "Finished"
          : T?.capacity === "Not reported"
            ? "In service"
            : T?.capacity || riderTamil("Scheduled", "திட்டமிட்டது"),
    );
    low.children[1].hidden = !T || !T.fresh;
    put($("h2", assigned), tamil ? localStop(U.stop) : U.stop);
    put($("button", assigned), stopActionLabel());
    put($("div div span:last-child", assigned), D.temporaryStop
      ? riderTamil("Temporary stop", "தற்காலிக நிறுத்தம்")
      : riderTamil("Assigned by college", "கல்லூரி ஒதுக்கிய நிறுத்தம்"));
    put(
      $("h2+span", assigned),
      riderTamil("Route ", "வழித்தடம் ") +
        U.route +
        " • " +
        (dir === "college" ? riderTamil("Pickup", "ஏறும் இடம்") : riderTamil("Drop-off", "இறங்கும் இடம்")) +
        (D.temporaryStop ? riderTamil(" · Until "," · முடிவு ") + prettyDay(D.temporaryStop.until) : ""),
    );
    bind($("button", assigned), requestStop);
    put(
      $("#hold-label"),
      disabled && !held
        ? status === "boarded"
          ? "Boarded"
          : closed
            ? D.service.closed
              ? "No service today"
              : dir === "home"
                ? "Boarding closed"
                : away
            : "Bus full"
        : label,
    );
    $("#hold-btn").disabled = disabled && !held;
    bind($("#hold-btn"), () => go("hold"));
    put(
      $("#hold-hint"),
      status === "boarded" ? riderTamil("Boarding confirmed","பேருந்தில் ஏறியது உறுதியானது") : held
        ? "Request saved · Tap to review"
        : disabled
          ? closed
            ? "Pickup closed"
            : "Bus full"
          : dir === "home"
            ? "Confirm boarding on campus for your journey home."
            : riderTamil("Confirm attendance at your assigned stop.", "உங்கள் நிறுத்தத்தில் வருகையை உறுதிசெய்யவும்."),
    );
    timeline.innerHTML = `<h2 class="font-headline text-title-lg">${bus} ${riderTamil("journey", "பயணம்")}</h2>
      <a class="pill" href="${esc(routesLink.getAttribute("href"))}">${riderTamil("Bus routes & timings", "வழித்தடங்கள் மற்றும் நேரங்கள்")}</a>
      ${D.timetable ? '<p class="small">2025–26 · Morning schedule, IST · Approximate map</p>' : ""}<div>${path
      .map((s, i) => {
        const current = T && i === T.idx && T.phase !== "ended",
          past = T && (i < T.idx || T.phase === "ended");
        return `<div class="waypoint ${past ? "past" : ""}"><i>${ic(current ? "directions_bus" : past ? "check_circle" : i === j ? "location_on" : "departure_board")}</i><div class="row ${i === j ? "gold" : current ? "mint" : ""}"><div><b>${esc(tamil ? localStop(s) : s)}</b><p class="small">${current ? (T.phase === "moving" ? "Next stop" : "Arrived") : past ? "Passed" : i === j ? riderTamil("Your stop", "உங்கள் நிறுத்தம்") : i === path.length - 1 ? riderTamil("Destination", "இலக்கு") : riderTamil("Scheduled", "திட்டமிட்டது")}</p></div><span>${T?.eta[i] != null ? T.eta[i] + " min" : !T ? esc(D.timetable?.[s] || "") : ""}</span></div></div>`;
      })
      .join("")}</div>`;
    homeTools(held);
    pickupProgress($("#hold-btn").parentElement);
    if (!ready && location.hash)
      setTimeout(() => timeline.scrollIntoView(), 100);
  } else if (page === "hold") {
    const card = $("#pickup-confirmed-card"),
      main = $("#pickup-default-card");
    pickupProgress(main.parentElement, main);
    main.hidden = held || status === "boarded";
    card.hidden = !held;
    $("#proximity-banner").hidden = dir === "home" || !T || n !== 2;
    put(
      $("#proximity-banner div span:last-child"),
      bus + " is two stops away.",
    );
    put(
      $("p", main),
      D.boarding +
        " • " +
        (status === "skipped" ? "Not travelling" : "Are you travelling today?"),
    );
    const here = !!(held && T && remaining === 0 && T.phase === "waiting");
    put($("h2", card), here ? "Your bus is here" : "Pickup requested");
    if (!$("#boarded"))
      card.insertAdjacentHTML(
        "beforeend",
        '<button class="action dark" id="boarded">I have boarded</button>',
      );
    $("#boarded").hidden = !here;
    bind($("#boarded"), async () => {
      await pickup("boarded");
      go("home");
    });
    put(
      $("h2+span", card),
      T
        ? "Added to your driver’s stop list."
        : "Saved for the driver who starts this trip.",
    );
    card.children[1].innerHTML = `<b>${esc(D.boarding)} • ${esc(bus)}</b><div class="small">Request order #${D.hold?.position} · A seat is not guaranteed.</div>`;
    bind($("button", card), () => pickup("cancelled"));
    if (!$("#hold-ready"))
      card.insertAdjacentHTML(
        "beforeend",
        '<button class="action" id="hold-ready"></button>',
      );
    const check = $("#hold-ready");
    check.hidden = here;
    check.disabled = !!D.checkin;
    put(check, D.checkin ? "Checked in" : "I’m at the boarding point");
    bind(check, checkIn);
    const b = $("#hold-place-btn");
    b.disabled = !!disabled;
    put(
      b.parentElement.lastElementChild,
      disabled
        ? closed
          ? "Pickup closed"
          : "Bus is full"
        : dir === "home"
          ? "Press and hold to board at campus."
          : "Press and hold to confirm your pickup.",
    );
    $("#not-travelling-btn").disabled = !!closed;
    bind($("#not-travelling-btn"), async () => {
      await pickup("skipped");
      toast("Not travelling on this trip.");
    });
    if (!ready) {
      let timer,
        done = false;
      const reset = () => {
        clearTimeout(timer);
        $("#hold-place-fill").style.width = "0";
      };
      b.onpointerdown = (e) => {
        if (b.disabled) return;
        done = false;
        b.setPointerCapture(e.pointerId);
        $("#hold-place-fill").style.width = "100%";
        timer = setTimeout(() => {
          done = true;
          reset();
          guard(() => pickup("waiting"));
        }, 650);
      };
      b.onpointercancel = b.onpointerup = reset;
      b.onclick = (e) => {
        if (!e.detail) guard(() => pickup("waiting"));
        else if (!done) toast("Keep pressing to confirm.");
      };
    }
    const toggle = $("#stay-ready-toggle");
    toggle.checked = pref.enabled;
    toggle.onchange = () => {
      pref.enabled = toggle.checked;
      guard(save);
    };
    put(
      $("#stay-ready-status"),
      pref.enabled ? "Arrival alerts are on" : "Arrival alerts are off",
    );
    put(
      $('section[aria-label^="Stay"] p'),
      "Choose a stop or time reminder for your trip.",
    );
    bind($("main a"), reminderSettings);
  } else if (page === "alarm") {
    put($("h1+span"), bus);
    put($("#view-alarm section div span:last-child"), away);
    const summary = $("#view-alarm img+div").children;
    put(summary[0], bus + " • " + U.stop);
    put(summary[1], result);
    put(summary[2], time);
    const [yes, open, dismiss] = all("#view-alarm button");
    yes.disabled = !!disabled && !held;
    bind(yes, async () => {
      if (!held) await pickup("waiting");
      go("hold");
    });
    bind(open, () => go("home"));
    bind(dismiss, async () => {
      if (D.messages.length) await update("read", { last: D.messages[0].id });
      go("home");
    });
    const switchTab = (i) => {
      ["alarm", "settings"].forEach((k, j) => {
        $("#view-" + k).hidden = i !== j;
        const b = $("#tab-" + k);
        b.setAttribute("aria-selected", i === j);
        b.style.background = i === j ? "#123c32" : "white";
        b.style.color = i === j ? "white" : "#171717";
      });
    };
    if (!ready) {
      window.onhashchange = () => switchTab(+(location.hash === "#settings"));
      switchTab(+(location.hash === "#settings"));
      bind($("#tab-alarm"), () => switchTab(0));
      bind($("#tab-settings"), () => switchTab(1));
    }
    const rules = $("#view-settings");
    put(
      $("p", rules),
      riderTamil("Select one of each. Tap again to disable. Keep this tab open for alerts.", "ஒவ்வொன்றிலும் ஒன்றைத் தேர்வு செய்க. நீக்க மீண்டும் தொடவும். பக்கத்தைத் திறந்து வைக்கவும்."),
    );
    all("section:first-child button", rules).forEach((b, i) => {
      const k = i < 3 ? "stops" : "minutes",
        val = [1, 2, 3, 5, 10, 15][i];
      b.className = "pill " + (pref[k] === val ? "chosen" : "");
      b.setAttribute("aria-pressed", pref[k] === val);
      bind(b, () => {
        pref[k] = val === pref[k] ? 0 : val;
        return save();
      });
    });
    all("input", rules).forEach((b, i) => {
      const k = i ? "vibrate" : "enabled";
      b.checked = pref[k];
      b.onchange = () => {
        pref[k] = b.checked;
        guard(save);
      };
    });
    put(all("input", rules)[1].previousElementSibling, "Vibration");
    const days = all("input", rules)[1].parentElement.nextElementSibling
      .lastElementChild;
    days.innerHTML = [..."MTWTFSS"]
      .map((x, i) =>
        button(x, "pill " + (pref.days.includes(i) ? "chosen" : "")),
      )
      .join("");
    days.style.cssText = "display:flex;gap:2px;flex-wrap:wrap";
    all("button", days).forEach((b, i) =>
      bind(b, () => {
        pref.days = pref.days.includes(i)
          ? pref.days.filter((x) => x !== i)
          : [...pref.days, i];
        return save();
      }),
    );
    bind(all("button", rules).slice(-1)[0], chime);
  } else if (page === "profile") {
    const [hero, stats, details] = all("main section");
    put($("h2", hero), U.name);
    put($("p", hero), U.role === "teacher" ? "Faculty member" : "Student");
    $("img", hero).src = "/assets/898418.png";
    const pills = all("p+div>span", hero);
    put(pills[0], U.id);
    put(pills[1], bus + " • " + U.stop);
    stats.innerHTML = `<b>Today's pickup</b><p class="small">${esc(status || "No request yet")} · Towards ${dir}</p><a href="${url("hold")}" class="pill">Pickup details</a>`;
    details.innerHTML = `<h2 class="font-headline text-title-lg">Transport details</h2>${[
      ["ID", U.id],
      ["Assigned route", U.route],
      ["Stop", U.stop],
      ...(D.temporaryStop
        ? [
            ["Temporary through", prettyDay(D.temporaryStop.until)],
            ["Regular stop", D.temporaryStop.regular],
          ]
        : []),
      ["College", "SJCE"],
      ...(D.office ? [["Office", D.office]] : []),
    ]
      .map(
        ([k, v]) =>
          `<div class="row small"><span>${k}</span><b>${esc(v)}</b></div>`,
      )
      .join("")}`;
    stats.insertAdjacentHTML("beforeend", '<button class="pill" id="rider-lang">' + ic("translate") + ' ' + (appLang() === "ta" ? "English" : "தமிழ்") + '</button>');
    bind($("#rider-lang"), () => {
      devicePrefs.lang = appLang() === "ta" ? "en" : "ta";
      devicePrefs.setItem("ride-lang-" + U.id, devicePrefs.lang);
      location.reload();
    });
    bind($("#profile-signout"), signout);
    const badge = $("#profile-status");
    badge.classList.toggle("pass-inactive", !D.pass.eligible);
    put(badge, D.pass.status + " Pass");
    stats.insertAdjacentHTML(
      "beforeend",
      '<div class="ride-pair"><button class="pill" id="profile-pass">Bus pass</button><button class="pill" id="profile-tools">Reminders</button></div>',
    );
    bind($("#profile-pass"), showPass);
    bind($("#profile-tools"), reminderSettings);
  } else if (page === "support") {
    $("header a").href = url("profile");
    $("header").lastElementChild.textContent = "SJCE Ride";
    $("main").innerHTML =
      `<h1 class="font-headline text-headline-lg-mobile">How can we help today?</h1><div class="panel stack mint"><h2>College Transport Desk</h2><button id="request-stop" class="action dark">${stopActionLabel()}</button><button id="report-issue" class="action">Report an issue</button></div><div class="stack"><h2 class="font-headline">Frequently asked questions</h2>
   <details class="panel"><summary>Can I change my stop?</summary><p class="small">${U.role === "teacher" ? teacherStopHelp : "Choose a stop and dates. After approval, your pickup and return stop change for those dates only. Your regular stop returns automatically."}</p></details>
   <details class="panel"><summary>How do reminders work?</summary><p class="small">Open Reminders on Home. Choose when to hear alerts and test the sound. Keep the tab open unless background notifications are enabled.</p></details>
   <details class="panel"><summary>Is a seat reserved?</summary><p class="small">A hold tells your driver where to wait. It does not reserve a seat.</p></details></div>
   <h2 class="font-headline">My reports</h2>${D.reports.map((r) => `<div class="panel stack">#${r.id} · ${esc(r.kind)} · ${esc(stopProgress(r))}<div class="small" translate="no">${esc(r.details)}</div></div>`).join("") || "No reports yet."}`;
    bind($("#request-stop"), requestStop);
    bind($("#report-issue"), report);
  }
}

function savedRoutes() {
  try {
    const routes = JSON.parse(store.routes || "[]");
    if (Array.isArray(routes) && routes.every(key => typeof key === "string")) return routes;
  } catch { /* Ignore a damaged route selection. */ }
  store.removeItem("routes");
  return [];
}
let selected = savedRoutes(),
  busNo = store.bus,
  confirmed = false,
  gpsWatch = null,
  lastGPS = 0,
  voiceKey = "";
function selectPath() {
  if (!selected.length) return [];
  const path = D.routes[selected[0]].slice();
  selected.slice(1).forEach((id) =>
    D.routes[id].forEach((s, i, stops) => {
      if (!path.includes(s))
        path.splice(
          path.indexOf(stops.slice(i + 1).find((x) => path.includes(x))),
          0,
          s,
        );
    }),
  );
  return dir === "home" ? path.reverse() : path;
}
async function startTrip() {
  store.sharing = !window.rideNative && devicePrefs.locate === "1" ? "on" : "off";
  try {
    return await update("start", { bus: busNo, routes: selected });
  } catch (err) {
    store.sharing = "off";
    throw err;
  }
}
function drivers() {
  const lang = appLang(),
    tr = (en, tamil, hindi) => trLang(en, tamil, hindi, lang);
  if (page === "live" && (!T || T.phase === "complete")) {
    stopGpsWatch();
    store.sharing = "off";
  }
  if (T && page !== (T.phase === "complete" ? "end" : "live"))
    return location.replace(url(T.phase === "complete" ? "end" : "live"));
  if (!T && ["end", "live"].includes(page))
    return location.replace(url("driver"));
  const keys = Object.keys(D.routes).sort((a,b) => a.localeCompare(b, "en", { numeric:true }));
  if (!D.buses[busNo])
    busNo = D.plans?.find(p => p.route && !D.taken.includes(p.route))?.bus || Object.keys(D.buses)[0];
  const plan = D.plans?.find(p => p.bus === busNo);
  // Only office assignments or explicit manual selections may start a trip.
  if (!store.routes || store.routes === "[]" || !selected.every(x => keys.includes(x))) {
    selected = plan?.route && keys.includes(plan.route) ? [plan.route] : [];
  }
  const starts = dir === "college" ? D.starts || {} : {};
  const departure = selected.map(k => starts[k]).filter(Boolean).sort()[0] || D.slots[dir] || "—";
  const stops = selectPath(),
    busy = D.service.closed || !selected.length || selected.some(x => D.taken.includes(x));
  const requested = D.requests.filter(r => selected.includes(r.route));
  if (page === "driver") {
    put($("#greeting-text"), tr("Hello, ", "வணக்கம், ", "नमस्ते, ") + U.name);
    $("header img").src = "/assets/898418.png";
    bind($("header button"), () => cycleLanguage(true));
    put($("#home-lang-badge"), lang === "en" ? "EN" : LANG_META[lang].name);
    bell(all("header button")[1]);
    put($("#active-bus-no"), tr("BUS NO. ", "பேருந்து ") + busNo);
    put($("#active-bus-plate"), D.buses[busNo]);
    $("#active-bus-plate+div").style.color = "#57647a";
    $("#active-bus-plate+div span").style.background = "#8798b5";
    put(
      $("#active-bus-plate+div span:last-child"),
      tr("GPS on trip screen", "பயணத்தில் GPS"),
    );
    const [assigned, directions, preview] = all("section");
    bind($("button", assigned), () =>
      choices(
        "Choose bus",
        Object.keys(D.buses).map((k) => "Bus " + k + " • " + D.buses[k]),
        (_, i) => {
          store.bus = busNo = Object.keys(D.buses)[i];
          selected = [];
          store.routes = "[]";
          render();
        },
      ),
    );
    all("button", directions).forEach((b, i) => {
      const k = i ? "home" : "college",
        chosen = dir === k;
      b.style.background = chosen ? "#152240" : "white";
      b.style.color = chosen ? "white" : "#152240";
      b.firstElementChild.style.color = chosen ? "#ffca28" : "#152240";
      put(
        b.lastElementChild,
        i
          ? tr("Towards Home", "வீடு நோக்கி")
          : tr("Towards College", "கல்லூரி நோக்கி"),
      );
      bind(b, () => {
        store.manualWindow = D.day + "/" + D.suggestedDirection;
        dir = store.dir = k;
        selected = [];
        store.routes = "[]";
        return update();
      });
    });
    put(
      $("h2", preview),
      selected.length ? tr("Route ", "வழித்தடம் ") + selected.join(" + ") + " • " + localStop(stops[0]) + " → " + localStop(stops.slice(-1)[0])
        : tr("Choose your route", "வழித்தடத்தைத் தேர்வு செய்யவும்"),
    );
    put(
      preview.firstElementChild.lastElementChild,
      D.service.closed ? "No service" : departure,
    );
    const previewMap = preview.children[1];
    if (!ready) {
      previewMap.innerHTML = "";
      previewMap.hidden = true;
      preview.insertAdjacentHTML(
        "beforeend",
        '<p class="small" id="pending"></p>',
      );
      all("#bus-sheet,#notif-sheet,#emergency-sheet").forEach((e) =>
        e.remove(),
      );
    }
    const total = requested.reduce((n, r) => n + r.total, 0);
    const pending = $("#pending");
    put(pending, D.service.closed ? D.service.label + tr(" · No service today"," · இன்று சேவை இல்லை")
      : !selected.length ? tr("No assigned route. Select a route before starting.","வழித்தடம் ஒதுக்கப்படவில்லை. தொடங்குமுன் தேர்வு செய்யவும்.")
      : busy ? tr("Slot already covered. Choose another route.", "வேறு பேருந்து செல்கிறது. வேறு வழியைத் தேர்ந்தெடுக்கவும்.")
      : tr(stops.length + " stops · " + total + (total === 1 ? " pickup request" : " pickup requests"), stops.length + " நிறுத்தங்கள் · " + total + " கோரிக்கைகள்"));
    let breakdown = $("#request-list");
    if (!breakdown) {
      pending.insertAdjacentHTML("afterend", '<details id="request-list"><summary></summary><div></div></details>');
      breakdown = $("#request-list");
    }
    breakdown.hidden = !total || busy;
    put($("summary", breakdown), tr("View pickup stops","ஏறும் இடங்கள்"));
    put($("div", breakdown), requested.map(r => localStop(r.stop) + " · " + r.total).join(" • "));
    if (!$("#driver-plan"))
      $("#pending").insertAdjacentHTML(
        "beforebegin",
        '<button class="ride-note" id="driver-plan"></button>',
      );

    put(
      $("#driver-plan"),
      [
        D.service.label,
        plan?.bay,
        plan?.capacity && plan.capacity + " capacity",
        tr("Calendar","நாட்காட்டி"),
      ]
        .filter(Boolean)
        .join(" · "),
    );
    bind($("#driver-plan"), serviceCalendar);
    const [start, choose] = all("a", root).filter(
      (a) => !a.closest(".leaflet-container"),
    );
    start.classList.toggle("disabled", busy);
    put(start.lastElementChild, tr("START TRIP", "பயணம் தொடங்கு", "यात्रा शुरू करें"));
    start.setAttribute("aria-disabled", String(busy));
    bind(start, () => { if (!busy) return startTrip(); });
    put(
      choose.lastElementChild,
      tr("SELECT OR CHANGE ROUTE", "வழியைத் தேர்ந்தெடுக்கவும்", "रूट चुनें या बदलें"),
    );
    choose.href = url("routes");
    const [voice, emergency] = all("footer button");
    put(
      $("#home-voice-label"),
      tr("Voice alerts", "குரல் அறிவிப்பு", "आवाज़ अलर्ट") +
        (devicePrefs.voice === "off" ? tr(" · OFF", " · இல்லை") : tr(" · ON", " · ஆம்")),
    );
    bind(voice, () => {
      devicePrefs.voice = devicePrefs.voice === "off" ? "on" : "off";
      if (devicePrefs.voice === "on") speak(voiceEnabledMsg());
      render();
    });
    bind(emergency, report);
  } else if (page === "routes") {
    const [host, area] = all("section");
    if (!ready) {
      $("svg", host).remove();
      host.lastElementChild.remove();
      host.style.height = "340px";
      $("a", host).href = url("driver");
      const [focus, plus, minus] = all("button", host);
      bind(focus, center);
      bind(plus, () => map.zoomIn());
      bind(minus, () => map.zoomOut());
      all("article", area).forEach((a) => a.remove());
      $("#combine-btn").outerHTML = '<input id="find-route" type="search" class="field" aria-label="Search routes" placeholder="Route number or stop"><div id="route-list"></div>';
      $("#find-route").oninput = render;
    }
    if (stops.length) draw(host, stops);
    else {
      // Leave the list available when the office has not assigned a route.
      host.style.height = "90px";
      all("button", host).forEach(b => b.hidden = true);
    }
    if (stops.length && host.style.height === "90px") {
      host.style.height = "340px";
      all("button", host).forEach(b => b.hidden = false);
      center();
    }
    put(
      $("#map-summary-pill"),
      selected.length ? selected.join(" + ") + " • " + stops.length + tr(" stops"," நிறுத்தங்கள்") : tr("Choose route","வழியைத் தேர்வு செய்க"),
    );
    put($("#combined-eta-badge"), departure);
    const list = $("#route-list");
    list.innerHTML =
      keys
        .map((k) => {
          const used = D.taken.includes(k),
            on = selected.includes(k);
          const total = D.requests
            .filter((r) => r.route === k)
            .reduce((a, b) => a + b.total, 0);
          return `<article class="row panel ${on && !used ? "mint" : ""}"><div><b>${tr("Route","வழித்தடம்")} ${esc(k)}${starts[k] ? " · " + esc(starts[k]) : ""}</b><p class="small">${esc(localStop(D.routes[k][0]))} · ${total} ${tr("requests","கோரிக்கைகள்")}</p></div>${button(used ? "Covered" : on ? "Selected" : "Select", "pill " + (on && !used ? "dark" : ""))}</article>`;
        })
        .join("") +
      '<p class="small">Choose up to two routes. Tap a selected route to remove it.</p><p class="small" style="margin-top:8px">' +
      stops.map(s => esc(localStop(s))).join(" → ") +
      "</p>";
    all("button", list).forEach((b, i) => {
      const k = keys[i];
      const search = $("#find-route").value.toLowerCase().trim();
      b.closest("article").hidden = ![k, ...D.routes[k]].join(" ").toLowerCase().includes(search);
      b.disabled = D.taken.includes(k);
      bind(b, () => {
        if (busy) selected = [k];
        else if (selected.includes(k)) {
          if (selected.length === 1)
            return toast("Select another route first.");
          selected = selected.filter((x) => x !== k);
        } else if (selected.length === 2)
          return toast("Deselect a route first.");
        else selected.push(k);
        store.routes = JSON.stringify(selected);
        render();
      });
    });
    bind($("a", area), () => { if (!busy) return startTrip(); });
    $("a", area).classList.toggle("disabled", busy);
  } else if (page === "live") live(tr);
  else if (page === "end") {
    put($("header img+span"), "SJCE Ride • Bus " + T.bus);
    put($("header>span"), "Final check");
    put($("h1+p"), T.path.slice(-1)[0]);
    const [arrival, covered] = all("main section>div");
    put(arrival.lastElementChild, fmt(T.arrived));
    put(covered.lastElementChild, T.covered);
    const check = $("#confirm-empty-btn"),
      end = $("#end-trip-link");
    const endSpeech = tr(
      "Final stop reached. Please check that the bus is empty before ending the trip.",
      "இறுதி நிறுத்தத்தை அடைந்துவிட்டோம். பயணத்தை முடிக்கும் முன் பேருந்தில் யாரும் இல்லை என்பதை உறுதிப்படுத்தவும்.",
      "अंतिम स्टॉप आ गया है। यात्रा समाप्त करने से पहले कृपया सुनिश्चित करें कि बस खाली है।",
    );
    if (voiceKey !== endSpeech && devicePrefs.voice !== "off")
      speak(endSpeech);
    voiceKey = endSpeech;
    bind(check, () => {
      confirmed = !confirmed;
      if (confirmed && devicePrefs.voice !== "off")
        speak(
          tr(
            "Bus confirmed empty. You can end the trip now.",
            "பேருந்து காலியாக இருப்பது உறுதி செய்யப்பட்டது. இப்போது பயணத்தை முடிக்கலாம்.",
            "बस खाली होने की पुष्टि हो गई है। अब आप यात्रा समाप्त कर सकते हैं।",
          ),
        );
      render();
    });
    check.setAttribute("aria-pressed", confirmed);
    put(
      $("#empty-check-icon"),
      confirmed ? "check_box" : "check_box_outline_blank",
    );
    end.classList.toggle("dark", confirmed);
    end.classList.toggle("disabled", !confirmed);
    $("#check-hint").hidden = confirmed;
    bind(end, async () => {
      if (confirmed) {
        store.routes = "[]";
        store.sharing = "off";
        stopGpsWatch();
        await update("end", { empty: confirmed });
      }
    });
  }
}
function gps() {
  if (gpsWatch !== null) {
    stopGpsWatch();
    store.sharing = "off";
    return render();
  }
  if (!window.rideNative && !navigator.geolocation)
    return toast("Use a secure connection to share your location.");
  if (
    window.rideNative &&
    !confirm(
      "Share GPS during this trip, including while the app is in the background? Stop GPS at any time on this screen.",
    )
  )
    return;
  if (
    practice &&
    !confirm("Share your live location with the other test accounts?")
  )
    return;
  store.sharing = "on";
  const receive = (pos) => {
    if (!T || locked || Date.now() - lastGPS < 3000) return;
    lastGPS = Date.now();
    guard(() =>
      update("gps", {
        lat: pos.coords.latitude,
        lon: pos.coords.longitude,
        accuracy: pos.coords.accuracy,
        timestamp: pos.timestamp / 1000,
      }),
    );
  };
  const failed = (err) => {
    toast("Location unavailable. Use stop controls while parked.");
    if (err.code === 1 && gpsWatch !== null) gps();
  };
  if (window.rideNative) {
    const watcher = window.rideNative.start(receive, failed);
    gpsWatch = watcher;
    watcher.catch((e) => {
      if (gpsWatch === watcher) {
        gpsWatch = null;
        store.sharing = "off";
        toast(e.message);
        render();
      }
    });
  } else
    gpsWatch = navigator.geolocation.watchPosition(receive, failed, {
      enableHighAccuracy: true,
      maximumAge: 4000,
      timeout: 25000,
    });

  render();
}
function tick() {
  if (page === "live" && T?.deadline) {
    const s = Math.max(
      0,
      T.deadline - D.now - Math.floor((Date.now() - stamp) / 1000),
    );
    put(
      $("#wait-countdown-card>div>div:last-child"),
      s === 60 ? "1:00" : "0:" + String(s).padStart(2, "0"),
    );
  }
}
function live(tr) {
  const host = $("section"),
    i = T.idx,
    s = T.path[i],
    arrived = T.phase === "waiting";
  if (!ready) {
    $("svg", host).remove();
    all("#bus-full-sheet,#skip-stop-sheet,#emergency-sheet").forEach((el) =>
      el.remove(),
    );
    $("main section").insertAdjacentHTML(
      "afterend",
      '<div class="row" id="tools">' +
        button("", "pill") +
        button("Stop list", "pill") +
        "</div>",
    );
    $("main").insertAdjacentHTML(
      "beforeend",
      '<p class="small">' + tr("Use controls only when parked. ", "பேருந்தை நிறுத்திய பின் மட்டுமே பயன்படுத்தவும். ") +
        (window.rideNative
          ? "Choose Share GPS to enable background tracking."
          : tr("GPS sharing needs an open tab.", "GPS பகிர்வுக்கு பக்கம் திறந்திருக்க வேண்டும்.")) +
        tr(" The line connects stops and is not driving guidance.</p>", " வரைபடம் வழிகாட்டி அல்ல.</p>"),
    );
  }
  draw(host, T.path, [42, 102]);
  const top = host.children[1],
    banner = host.children[2],
    card = $("#pickup-toast"),
    wait = $("#wait-countdown-card");
  const count = D.counts[s] || { student: 0, teacher: 0 },
    total = count.student + count.teacher;
  put(top.firstElementChild.firstElementChild, "Bus " + T.bus);
  put(top.firstElementChild.lastElementChild, statusGPS());
  top.firstElementChild.lastElementChild.style.color = T.fresh
    ? "#187940"
    : "#57647a";
  const [audio, inbox] = all("button", top);
  bell(inbox);
  const baseSpeech = tr(
    (arrived ? "At " : "Next stop, ") +
      s +
      (total ? ". " + waitText(total, arrived, "en") : "."),
    arrived
      ? localStop(s, "ta") +
          " நிறுத்தத்தை அடைந்துவிட்டோம்." +
          (total ? " " + waitText(total, true, "ta") : "")
      : "அடுத்த நிறுத்தம், " +
          localStop(s, "ta") +
          "." +
          (total ? " " + waitText(total, false, "ta") : ""),
    arrived
      ? "हम " +
          localStop(s, "hi") +
          " स्टॉप पर पहुंच गए हैं।" +
          (total ? " " + waitText(total, true, "hi") : "")
      : "अगला स्टॉप, " +
          localStop(s, "hi") +
          "।" +
          (total ? " " + waitText(total, false, "hi") : ""),
  );
  const boardedStop = boardingAnnouncement;
  if (boardedStop && boardedStop !== s) boardingAnnouncement = null;
  const speech =
    boardedStop && boardedStop !== s
      ? tr(
          "Boarding confirmed at " + boardedStop + ". " + baseSpeech,
          localStop(boardedStop, "ta") +
            " நிறுத்தத்தில் பயணிகள் அனைவரும் ஏறிவிட்டனர். " +
            baseSpeech,
          localStop(boardedStop, "hi") +
            " स्टॉप पर सभी यात्री चढ़ गए हैं। " +
            baseSpeech,
        )
      : baseSpeech;
  if (voiceKey !== speech && devicePrefs.voice !== "off") speak(speech);
  voiceKey = speech;
  bind(audio, () => speak(speech));
  bind($("#nav-mic-btn"), () => speak(speech));
  put($("#nav-voice-caption"), speech);
  bind($("#nav-mic-btn+button"), center);
  const labels = all("span", banner);
  put(labels[0], "location_on");
  put(labels[1], localStop(s));
  put(
    labels[2],
    arrived ? "At stop" : total ? "Pickup requested" : "No requests",
  );
  const arrive = $("a", banner);
  put(
    arrive,
    arrived ? tr("Depart", "புறப்படு", "प्रस्थान") : tr("Arrive", "வருகை", "पहुंचे"),
  );
  arrive.classList.toggle("disabled", !!T.deadline);
  arrive.style.padding = "12px";
  bind(arrive, () => update(arrived ? "depart" : "arrive"));
  card.hidden = arrived || !total;
  wait.hidden = !arrived || !T.deadline;
  if (!card.hidden) {
    const readyAtStop = D.readyCounts?.[s] || 0;
    card.innerHTML = `<div class="row"><strong>${tr("WAIT AT", "காத்திருங்கள்", "रुकें")} ${esc(localStop(s))}</strong>${ic("location_on")}</div><p class="small">${readyAtStop} ${tr("checked in","வந்துள்ளனர்")} · ${total-readyAtStop} ${tr("yet to check in","இன்னும் வரவில்லை")}</p>`;
  }
  if (!wait.hidden) {
    put($("span", wait), tr("WAIT AT ", "காத்திருங்கள் ", "रुकें ") + localStop(s));
    put(
      all("span", wait)[1],
      total + tr(" requested · ", " கோரிக்கை · ") + (D.readyCounts?.[s] || 0) + tr(" checked in", " வருகை"),
    );
    const [board, cont] = all("button", wait);
    put(board, tr("ALL BOARDED", "அனைவரும் ஏறினர்", "सभी चढ़ गए"));
    put(cont, tr("Stop list", "நிறுத்தங்கள்", "स्टॉप सूची"));
    cont.disabled = false;
    bind(cont, () => $("#tools button:nth-child(2)").click());
    bind(board, async () => {
      boardingAnnouncement = s;
      try {
        await update("depart", { boarded: true });
      } catch (err) {
        boardingAnnouncement = null;
        throw err;
      }
    });
    tick();
  }
  if (!$("#driver-incident"))
    $("main").insertAdjacentHTML(
      "afterbegin",
      '<div class="stack" id="driver-incident"></div>',
    );
  $("#driver-incident").innerHTML = incidentPanel();
  $("#driver-incident").hidden = !D.incidents?.length;
  const box = $("main section"),
    x = box.children;
  put(x[0].lastElementChild, T.path.length - i + " stops left");
  put(x[0].firstElementChild, arrived ? "At stop" : "Next stop");
  put(x[1], localStop(s));
  put(
    x[2].firstElementChild,
    T.capacity === "Not reported" ? tr("Occupancy unknown","இடவசதி தெரியவில்லை") : T.capacity,
  );
  put(x[2].lastElementChild, arrived ? "Arrived" : "~" + T.eta[i] + " min");
  x[3].firstElementChild.style.width =
    (100 * (i + Number(arrived))) / T.path.length + "%";
  const numbers = x[4].lastElementChild.children;
  put(
    numbers[0],
    count.student + (count.student === 1 ? " student" : " students"),
  );
  put(
    numbers[1],
    count.teacher + (count.teacher === 1 ? " teacher" : " teachers"),
  );
  const [share, list] = $("#tools").children;
  put(share, gpsWatch !== null ? "Stop GPS" : "Share GPS");
  share.classList.toggle("dark", gpsWatch !== null);
  bind(share, gps);
  bind(list, () =>
    modal(
      "Stops remaining",
      T.path
        .slice(i)
        .map(
          (stop) =>
            `<div class="panel"><b>${esc(localStop(stop))}</b><p class="small">${D.counts[stop]?.student || 0} ${tr("students","மாணவர்கள்")} · ${D.counts[stop]?.teacher || 0} ${tr("teachers","ஆசிரியர்கள்")} · ${D.readyCounts?.[stop] || 0} ${tr("checked in","வந்துள்ளனர்")}</p></div>`,
        )
        .join(""),
    ),
  );

  const [cap, skip, emergency] = all("main>div:not(#tools)>button");
  put(cap, tr("CAPACITY", "இடம்", "क्षमता"));
  put(skip, tr("SKIP STOP", "தவிர்", "स्टॉप छोड़ें"));
  put(emergency, tr("EMERGENCY", "அவசரம்", "आपातकाल"));
  bind(cap, () =>
    choices(
      "Bus capacity",
      ["Seats available", "Standing only", "Full"],
      (value) => update("capacity", { value }),
    ),
  );
  skip.disabled = arrived || i === T.path.length - 1;
  bind(skip, () =>
    choices(
      tr("Skip " + s + "?", localStop(s) + " நிறுத்தத்தைத் தவிர்க்கவா?"),
      ["No requests", "Bus full", "Road blocked"],
      (reason) => update("skip", { reason }),
    ),
  );
  bind(emergency, report);
}
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
// Keep the ride mounted while switching tabs so GPS and the wait timer continue.
function driverNavigation() {
  if (U?.role !== "driver") return;
  const lang = appLang();
  const label = (en, ta, hi) => trLang(en, ta, hi, lang);
  if (!$("#driver-tabs")) {
    document.body.insertAdjacentHTML(
      "beforeend",
      `
      <div id="driver-account" hidden>
        <div class="account-top"><h1 tabindex="-1"></h1><button aria-label="Notifications">${ic("notifications")}<i></i></button></div>
        <div class="identity"><div class="portrait"></div><h2></h2><p></p></div>
        <div class="account-info"></div>
        <div class="account-preferences">
          <button id="driver-language"></button>
          <button id="driver-sound"></button>
        </div>
        <button id="driver-logout" class="action"></button>
      </div>
      <nav id="driver-tabs" aria-label="Driver navigation">
        <button type="button" aria-controls="ride-view">${ic("directions_bus")}<b></b></button>
        <button type="button" aria-controls="driver-account">${ic("person")}<b></b></button>
      </nav>`,
    );
    root.id = "ride-view";
    let scroll = 0;
    const show = () => {
      const onProfile = location.hash === "#profile";
      if (onProfile && !root.hidden) scroll = window.scrollY;
      root.hidden = onProfile;
      $("#driver-account").hidden = !onProfile;
      all("#driver-tabs button").forEach((b, i) =>
        b.setAttribute(
          "aria-current",
          i === Number(onProfile) ? "page" : "false",
        ),
      );
      if (onProfile) $("#driver-account h1").focus({ preventScroll: true });
      else if (map) requestAnimationFrame(() => map.invalidateSize());
      window.scrollTo(0, onProfile ? 0 : scroll);
    };
    all("#driver-tabs button").forEach((b, i) =>
      bind(b, () => {
        history.replaceState(
          null,
          "",
          location.pathname + location.search + (i ? "#profile" : ""),
        );
        show();
      }),
    );
    window.addEventListener("hashchange", show);
    bind($("#driver-logout"), signout);
    bind($("#driver-language"), () => cycleLanguage(true));
    bind($("#driver-sound"), () => {
      devicePrefs.voice = devicePrefs.voice === "off" ? "on" : "off";
      if (devicePrefs.voice === "on") speak(voiceEnabledMsg());
      render();
    });
    show();
  }
  if (D.pushKey && !$("#driver-push") && !window.rideNative) {
    $("#driver-language").insertAdjacentHTML(
      "beforebegin",
      '<div id="driver-push"></div>',
    );
    pushControl($("#driver-push"));
  }
  const tabs = all("#driver-tabs b");
  put(tabs[0], label("Ride", "பயணம்", "यात्रा"));
  put(tabs[1], label("Profile", "சுயவிவரம்", "प्रोफ़ाइल"));
  put(
    $("#driver-account h1"),
    label("My profile", "என் சுயவிவரம்", "मेरा प्रोफ़ाइल"),
  );
  bell($(".account-top button"));
  const portrait = $(".portrait");
  if (!portrait.childNodes.length) {
    put(portrait, U.name.slice(0, 1).toUpperCase());
  }
  put($(".identity h2"), U.name);
  put(
    $(".identity p"),
    label("Bus driver", "பேருந்து ஓட்டுநர்", "बस चालक") + " · SJCE Transport",
  );
  const bus = T?.bus || busNo,
    direction = T?.direction || dir;
  const items = [
    ["call", label("Phone number", "தொலைபேசி", "फ़ोन नंबर"), U.id],
    [
      "directions_bus",
      label(T ? "Current bus" : "Selected bus", "பேருந்து", "बस"),
      bus + " · " + D.buses[bus],
    ],
    [
      "route",
      label("Direction", "திசை", "दिशा"),
      direction === "college"
        ? label("Towards College", "கல்லூரி நோக்கி", "कॉलेज की ओर")
        : label("Towards Home", "வீடு நோக்கி", "घर की ओर"),
    ],
    [
      "schedule",
      label("Trip status", "பயண நிலை", "यात्रा स्थिति"),
      T
        ? T.phase === "complete"
          ? label("Final check", "இறுதி சரிபார்ப்பு", "अंतिम जांच")
          : label("On trip", "பயணத்தில்", "यात्रा पर")
        : label("Off trip", "பயணம் இல்லை", "यात्रा बंद"),
    ],
  ];
  const row = (icon, caption, value) =>
    `<span class="material-symbols-outlined" aria-hidden="true">${icon}</span><span>${esc(caption)}</span><strong>${esc(value)}</strong>`;
  $(".account-info").innerHTML = items
    .map((x) => "<div>" + row(...x) + "</div>")
    .join("");
  $("#driver-language").innerHTML =
    row("translate", label("Language", "மொழி", "भाषा"), LANG_META[lang].name) +
    ic("chevron_right");
  const voice = devicePrefs.voice !== "off";
  $("#driver-sound").setAttribute("aria-pressed", voice);
  $("#driver-sound").innerHTML =
    row(
      voice ? "volume_up" : "volume_off",
      label("Voice alerts", "குரல் அறிவிப்பு", "आवाज़ अलर्ट"),
      voice ? label("On", "ஆம்", "चालू") : label("Off", "இல்லை", "बंद"),
    ) + ic(voice ? "toggle_on" : "toggle_off");
  $("#driver-logout").innerHTML =
    ic("logout") + " " + label("Sign out", "வெளியேறு", "साइन आउट");
}

function render() {
  if (
    (U.role === "driver") !==
    ["driver", "routes", "live", "end"].includes(page)
  )
    return location.replace(url(U.role === "driver" ? "driver" : "home"));
  if (U.role === "driver") {
    drivers();
    driverNavigation();
  } else rider();
  translatePanel(document.body);
  ready = true;
}
async function boot() {
  document.documentElement.lang = appLang();
  if (page === "register") {
    if (!tabStorage) throw Error("Allow site storage or open this link in your browser to sign in.");
    await setupRegistration();
  } else if (page === "login") {
    const params = new URLSearchParams(location.search);
    if (params.has("setup") || !LANG_ORDER.includes(devicePrefs.getItem("ride-welcome"))) {
      if (params.has("setup")) {
        params.delete("setup");
        history.replaceState(null, "", location.pathname + (params.size ? "?" + params : "") + location.hash);
      }
      await welcome();
      document.body.classList.add("loading");
    }
    await login();
  } else if (["gps", "language"].includes(page)) {
    return location.replace("/?setup=1");
  } else {
    if (!store.token) return location.replace("/");

    try {
      await update();
    } catch (error) {
      // Retry only the initial dashboard read, never a sign-in or ride action.
      if (!error.retryable) throw error;
      await new Promise(resolve => setTimeout(resolve, 700));
      await update();
    }
    if (page === "live") {
      setInterval(tick, 500);
      if (store.sharing === "on" && T) gps();
    }
    let polling = false;
    setInterval(async () => {
      if (polling || (document.hidden && page !== "live")) return;
      polling = true;
      try {
        await update();
      } catch (e) {
        $("#offline").hidden = false;
        console.error(e);
      } finally {
        polling = false;
      }
    }, 3000);
    document.addEventListener("pointerdown", unlock, { once: true });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) guard(() => update());
    });
  }
  translatePanel(document.body);
  document.body.classList.remove("loading");
}
boot().catch((e) => {
  if (e.redirecting) return;
  console.error(e);
  document.body.classList.remove("loading");
  root.classList.remove("welcome-mode");
  root.innerHTML =
    '<div class="panel stack"><h2>Unable to open this page</h2><p role="alert"></p>' +
    '<button type="button" class="action dark">Try again</button>' +
    '<a href="/" class="action">Back to sign in</a></div>';
  put($("p", root), e.retryable ? "Check your connection and try again." : e.message);
  $("button", root).onclick = () => location.reload();
  translatePanel(root);
});
