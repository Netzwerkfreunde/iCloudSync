// Opens the app's main window once upstream's iCloudSync.js is loaded.
Ext.onReady(function () {
    document.documentElement.lang = { ger: "de", nld: "nl", chs: "zh" }[ICS_ENV.lang] || "en";
    new SYNO.SDS.iCloudSync.Instance({}).onStart();
});
