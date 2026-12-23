// Login page, and on first start the page that sets the password.
(function () {
    "use strict";
    var TEXTS = {
        enu: { intro: "Choose a password for this app. The setup code is in the container log.", code: "Setup code",
               password: "Password", repeat: "Repeat password", submit_setup: "Set password", submit: "Sign in",
               wrong_code: "The setup code is not correct.", wrong_password: "The password is not correct.",
               password_too_short: "The password needs at least {0} characters.", mismatch: "The passwords do not match.",
               too_many: "Too many attempts. Try again in 5 minutes.", failed: "The server could not be reached." },
        ger: { intro: "Lege ein Passwort für diese App fest. Der Einrichtungscode steht im Container-Protokoll.", code: "Einrichtungscode",
               password: "Passwort", repeat: "Passwort wiederholen", submit_setup: "Passwort festlegen", submit: "Anmelden",
               wrong_code: "Der Einrichtungscode stimmt nicht.", wrong_password: "Das Passwort stimmt nicht.",
               password_too_short: "Das Passwort braucht mindestens {0} Zeichen.", mismatch: "Die Passwörter stimmen nicht überein.",
               too_many: "Zu viele Versuche. Versuche es in 5 Minuten noch einmal.", failed: "Der Server ist nicht erreichbar." },
        nld: { intro: "Kies een wachtwoord voor deze app. De installatiecode staat in het containerlogboek.", code: "Installatiecode",
               password: "Wachtwoord", repeat: "Wachtwoord herhalen", submit_setup: "Wachtwoord instellen", submit: "Aanmelden",
               wrong_code: "De installatiecode klopt niet.", wrong_password: "Het wachtwoord klopt niet.",
               password_too_short: "Het wachtwoord moet minstens {0} tekens hebben.", mismatch: "De wachtwoorden komen niet overeen.",
               too_many: "Te veel pogingen. Probeer het over 5 minuten opnieuw.", failed: "De server is niet bereikbaar." },
        chs: { intro: "请为此应用设置密码。设置码位于容器日志中。", code: "设置码",
               password: "密码", repeat: "重复密码", submit_setup: "设置密码", submit: "登录",
               wrong_code: "设置码不正确。", wrong_password: "密码不正确。",
               password_too_short: "密码至少需要 {0} 个字符。", mismatch: "两次输入的密码不一致。",
               too_many: "尝试次数过多，请 5 分钟后再试。", failed: "无法连接服务器。" }
    };
    var form = document.getElementById("form"), error = document.getElementById("error");
    var button = form.querySelector("button"), setup = false, min = 10, t = TEXTS.enu;

    fetch("/auth/state").then(function (r) { return r.json(); }).then(function (state) {
        setup = state.setup;
        min = state.min_password;
        t = TEXTS[state.lang] || TEXTS.enu;
        document.documentElement.lang = { ger: "de", nld: "nl", chs: "zh" }[state.lang] || "en";
        document.getElementById("intro").textContent = setup ? t.intro : "";
        form.querySelectorAll("label").forEach(function (l) { l.textContent = t[l.htmlFor]; });
        form.querySelectorAll("[data-setup]").forEach(function (d) { d.hidden = !setup; });
        form.password.autocomplete = setup ? "new-password" : "current-password";
        button.textContent = setup ? t.submit_setup : t.submit;
        form.hidden = false;
        (setup ? form.code : form.password).focus();
    });

    form.addEventListener("submit", function (e) {
        e.preventDefault();
        error.textContent = "";
        if (setup && form.password.value.length < min) return show("password_too_short");
        if (setup && form.password.value !== document.getElementById("repeat").value) return show("mismatch");
        button.disabled = true;
        fetch(setup ? "/auth/setup" : "/auth/login", { method: "POST", body: new URLSearchParams(new FormData(form)) })
            .then(function (r) { return r.json(); })
            .then(function (r) {
                if (r.success) return location.reload();
                button.disabled = false;
                if (r.error === "already_set_up") return location.reload();
                show(r.error);
            })
            .catch(function () { button.disabled = false; show("failed"); });
    });

    function show(key) {
        error.textContent = (t[key] || t.failed).replace("{0}", min);
    }
})();
