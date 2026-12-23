// Login page, and on first start the page that sets the password.
(function () {
    "use strict";
    var TEXTS = {
        enu: { intro: "Choose a password for this app. The setup code is in the container log.", code: "Setup code",
               password: "Password", repeat: "Repeat password", submit_setup: "Set password", submit: "Sign in",
               wrong_code: "The setup code is not correct.", wrong_password: "The password is not correct.",
               password_too_short: "The password needs at least {0} characters.", mismatch: "The passwords do not match.",
               too_many: "Too many attempts. Try again in 5 minutes.", failed: "The server could not be reached.",
               username: "NAS user name",
               intro_nas: "Sign in with your NAS account.",
               intro_app: "App password of the administrator, in case the NAS login does not work.",
               intro_otp: "Enter the code from your authenticator app.",
               otp: "2FA code",
               to_app: "Use the app password",
               to_nas: "Sign in with a NAS account",
               back: "Back",
               wrong_nas_login: "User name or password is not correct.",
               wrong_otp: "The code is not correct.",
               otp_expired: "The sign-in took too long. Please start again.",
               account_disabled: "This NAS account is disabled.",
               ugos_refused: "UGOS refused the sign-in. The reason is in the container log.",
               ugos_unreachable: "UGOS did not answer as expected. Use the app password; details are in the container log.",
               ugos_needs_setup: "UGOS wants you to change your password or set up 2FA first. Sign in to UGOS once, then try again.",
               no_home: "This NAS user has no home folder. Turn on the personal folder in UGOS first.",
               https_required: "Please open this page with https://." },
        ger: { intro: "Lege ein Passwort für diese App fest. Der Einrichtungscode steht im Container-Protokoll.", code: "Einrichtungscode",
               password: "Passwort", repeat: "Passwort wiederholen", submit_setup: "Passwort festlegen", submit: "Anmelden",
               wrong_code: "Der Einrichtungscode stimmt nicht.", wrong_password: "Das Passwort stimmt nicht.",
               password_too_short: "Das Passwort braucht mindestens {0} Zeichen.", mismatch: "Die Passwörter stimmen nicht überein.",
               too_many: "Zu viele Versuche. Versuche es in 5 Minuten noch einmal.", failed: "Der Server ist nicht erreichbar.",
               username: "NAS-Benutzername",
               intro_nas: "Melde dich mit deinem NAS-Konto an.",
               intro_app: "App-Passwort des Administrators, falls die NAS-Anmeldung nicht geht.",
               intro_otp: "Gib den Code aus deiner Authenticator-App ein.",
               otp: "2FA-Code",
               to_app: "App-Passwort verwenden",
               to_nas: "Mit NAS-Konto anmelden",
               back: "Zurück",
               wrong_nas_login: "Benutzername oder Passwort stimmt nicht.",
               wrong_otp: "Der Code stimmt nicht.",
               otp_expired: "Die Anmeldung hat zu lange gedauert. Bitte beginne noch einmal.",
               account_disabled: "Dieses NAS-Konto ist deaktiviert.",
               ugos_refused: "UGOS hat die Anmeldung abgelehnt. Der Grund steht im Container-Protokoll.",
               ugos_unreachable: "UGOS hat nicht wie erwartet geantwortet. Nutze das App-Passwort; Details stehen im Container-Protokoll.",
               ugos_needs_setup: "UGOS verlangt zuerst ein neues Passwort oder die Einrichtung von 2FA. Melde dich einmal in UGOS an und versuche es dann erneut.",
               no_home: "Dieser NAS-Benutzer hat keinen persönlichen Ordner. Schalte ihn zuerst in UGOS ein.",
               https_required: "Bitte öffne diese Seite mit https://." },
        nld: { intro: "Kies een wachtwoord voor deze app. De installatiecode staat in het containerlogboek.", code: "Installatiecode",
               password: "Wachtwoord", repeat: "Wachtwoord herhalen", submit_setup: "Wachtwoord instellen", submit: "Aanmelden",
               wrong_code: "De installatiecode klopt niet.", wrong_password: "Het wachtwoord klopt niet.",
               password_too_short: "Het wachtwoord moet minstens {0} tekens hebben.", mismatch: "De wachtwoorden komen niet overeen.",
               too_many: "Te veel pogingen. Probeer het over 5 minuten opnieuw.", failed: "De server is niet bereikbaar.",
               username: "NAS-gebruikersnaam",
               intro_nas: "Meld je aan met je NAS-account.",
               intro_app: "App-wachtwoord van de beheerder, voor als de NAS-aanmelding niet werkt.",
               intro_otp: "Voer de code uit je authenticator-app in.",
               otp: "2FA-code",
               to_app: "App-wachtwoord gebruiken",
               to_nas: "Aanmelden met NAS-account",
               back: "Terug",
               wrong_nas_login: "Gebruikersnaam of wachtwoord klopt niet.",
               wrong_otp: "De code klopt niet.",
               otp_expired: "Het aanmelden duurde te lang. Begin opnieuw.",
               account_disabled: "Dit NAS-account is uitgeschakeld.",
               ugos_refused: "UGOS heeft de aanmelding geweigerd. De reden staat in het containerlogboek.",
               ugos_unreachable: "UGOS antwoordde niet zoals verwacht. Gebruik het app-wachtwoord; details staan in het containerlogboek.",
               ugos_needs_setup: "UGOS wil eerst een nieuw wachtwoord of het instellen van 2FA. Meld je één keer aan bij UGOS en probeer het opnieuw.",
               no_home: "Deze NAS-gebruiker heeft geen persoonlijke map. Schakel die eerst in UGOS in.",
               https_required: "Open deze pagina met https://." },
        chs: { intro: "请为此应用设置密码。设置码位于容器日志中。", code: "设置码",
               password: "密码", repeat: "重复密码", submit_setup: "设置密码", submit: "登录",
               wrong_code: "设置码不正确。", wrong_password: "密码不正确。",
               password_too_short: "密码至少需要 {0} 个字符。", mismatch: "两次输入的密码不一致。",
               too_many: "尝试次数过多，请 5 分钟后再试。", failed: "无法连接服务器。",
               username: "NAS 用户名",
               intro_nas: "使用您的 NAS 账户登录。",
               intro_app: "管理员的应用密码，用于 NAS 登录不可用时。",
               intro_otp: "请输入身份验证器应用中的验证码。",
               otp: "双重验证码",
               to_app: "使用应用密码",
               to_nas: "使用 NAS 账户登录",
               back: "返回",
               wrong_nas_login: "用户名或密码不正确。",
               wrong_otp: "验证码不正确。",
               otp_expired: "登录超时，请重新开始。",
               account_disabled: "此 NAS 账户已停用。",
               ugos_refused: "UGOS 拒绝了登录，原因见容器日志。",
               ugos_unreachable: "UGOS 未按预期响应。请使用应用密码；详情见容器日志。",
               ugos_needs_setup: "UGOS 要求先修改密码或设置双重验证。请先登录一次 UGOS，然后重试。",
               no_home: "此 NAS 用户没有个人文件夹。请先在 UGOS 中启用。",
               https_required: "请使用 https:// 打开此页面。" }
    };
    var form = document.getElementById("form"), error = document.getElementById("error");
    var button = form.querySelector("button[type=submit]"), change = document.getElementById("switch");
    var field = function (id) { return document.getElementById(id); };
    // nas: NAS account; otp: its 2FA code; app: app password; setup: first start
    var mode = "app", nas = false, ticket = "", min = 10, t = TEXTS.enu;
    var URLS = { nas: "/auth/nas", otp: "/auth/otp", app: "/auth/login", setup: "/auth/setup" };

    fetch("/auth/state").then(function (r) { return r.json(); }).then(function (state) {
        nas = state.nas;
        min = state.min_password;
        t = TEXTS[state.lang] || TEXTS.enu;
        document.documentElement.lang = { ger: "de", nld: "nl", chs: "zh" }[state.lang] || "en";
        form.querySelectorAll("label").forEach(function (l) { l.textContent = t[l.htmlFor]; });
        form.hidden = false;
        enter(state.setup ? "setup" : nas ? "nas" : "app");
    });

    function enter(next) {
        mode = next;
        error.textContent = "";
        field("intro").textContent = { setup: t.intro, nas: t.intro_nas, otp: t.intro_otp, app: nas ? t.intro_app : "" }[mode];
        form.querySelectorAll("[data-mode]").forEach(function (d) {
            d.hidden = d.dataset.mode.split(" ").indexOf(mode) < 0;
        });
        form.querySelector("label[for=code]").textContent = mode === "otp" ? t.otp : t.code;
        field("code").value = "";
        field("code").autocomplete = mode === "otp" ? "one-time-code" : "off";
        field("code").inputMode = mode === "otp" ? "numeric" : "text";
        field("password").autocomplete = mode === "setup" ? "new-password" : "current-password";
        button.textContent = mode === "setup" ? t.submit_setup : t.submit;
        change.hidden = !nas || mode === "setup";
        change.textContent = { nas: t.to_app, app: t.to_nas, otp: t.back }[mode] || "";
        field({ nas: "username", app: "password" }[mode] || "code").focus();
    }

    change.addEventListener("click", function () {
        field("password").value = "";
        enter(mode === "nas" ? "app" : "nas");
    });

    form.addEventListener("submit", function (e) {
        e.preventDefault();
        error.textContent = "";
        var password = field("password").value, data = new URLSearchParams();
        if (mode === "setup" && password.length < min) return show("password_too_short");
        if (mode === "setup" && password !== field("repeat").value) return show("mismatch");
        if (mode === "nas") data.set("username", field("username").value);
        if (mode === "otp") data.set("ticket", ticket); else data.set("password", password);
        if (mode === "otp" || mode === "setup") data.set("code", field("code").value);
        button.disabled = true;
        fetch(URLS[mode], { method: "POST", body: data })
            .then(function (r) { return r.json(); })
            .then(function (r) {
                if (r.success || r.error === "already_set_up") return location.reload();
                button.disabled = false;
                if (r.error === "otp") {
                    ticket = r.ticket;
                    field("password").value = "";
                    return enter("otp");
                }
                if (r.error === "otp_expired") enter("nas");
                show(r.error);
            })
            .catch(function () { button.disabled = false; show("failed"); });
    });

    function show(key) {
        error.textContent = (t[key] || t.failed).replace("{0}", min);
    }
})();
