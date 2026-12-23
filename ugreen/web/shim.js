// ============================================================
// The parts of Synology DSM that upstream's iCloudSync.js uses,
// rebuilt on plain Ext JS 3.4 (GPLv3, see ext/README.md).
//
// Upstream's file stays untouched, so its updates can be merged.
// Contains no Synology code or images.
// ============================================================
Ext.BLANK_IMAGE_URL = "/web/ext/resources/images/default/s.gif";
Ext.ns("SYNO.SDS.Utils.FileChooser", "SYNO.ux", "SYNO.API");

// --- DSM globals: texts and session ---
window._TT = function (app, section, key) {
    return (ICS_ENV.texts[section] || {})[key] || "";
};
window._S = function (key) {
    return key === "user" ? ICS_ENV.user : "";
};

// --- Ext.define / callParent (Ext JS 4 style, which DSM backported) ---
Ext.define = function (name, body) {
    var resolve = function (path) {
        return path.split(".").reduce(function (o, k) { return o && o[k]; }, window);
    };
    var parent = resolve(body.extend);
    if (!parent) throw new Error(name + ": unknown base class " + body.extend);
    var members = Ext.apply({}, body);
    delete members.extend;
    if (!body.hasOwnProperty("constructor")) {
        members.constructor = function () { parent.apply(this, arguments); };
    }
    var cls = Ext.extend(parent, members);
    // callParent finds the parent method through its caller
    Object.keys(members).concat("constructor").forEach(function (k) {
        if (typeof members[k] === "function") {
            members[k].$owner = cls;
            members[k].$name = k;
        }
    });
    cls.prototype.callParent = function (args) {
        var method = Ext.define._caller(arguments.callee.caller);
        return method.$owner.superclass[method.$name].apply(this, args || []);
    };
    var cut = name.lastIndexOf(".");
    Ext.ns(name.substr(0, cut))[name.substr(cut + 1)] = cls;
    return cls;
};
Ext.define._caller = function (fn) {
    if (!fn || !fn.$owner) throw new Error("callParent outside of a class method");
    return fn;
};

// Ext 3 writes emptyText into the field as its value: a password field would
// show it as dots, and typing exactly that text would count as empty.
Ext.override(Ext.form.TextField, {
    applyEmptyText: function () {
        if (!this.rendered || !this.emptyText) return;
        this.el.dom.placeholder = this.emptyText;
        this.emptyText = null;
    }
});

// --- SYNO.ux: DSM's widgets. Names and options, not the exact look ---
(function () {
    // btnStyle "blue" (main action) and "red" (deletes something)
    SYNO.ux.Button = Ext.extend(Ext.Button, {
        initComponent: function () {
            if (this.btnStyle) this.cls = (this.cls || "") + " syno-ux-button-" + this.btnStyle;
            SYNO.ux.Button.superclass.initComponent.call(this);
        }
    });
    // Ext 3 boxes are 22 px high; DSM's fields are taller and set by CSS
    var tall = { height: 28 };
    SYNO.ux.TextField = Ext.extend(Ext.form.TextField, tall);
    SYNO.ux.TextFilter = Ext.extend(Ext.form.TextField, tall);
    SYNO.ux.NumberField = Ext.extend(Ext.form.NumberField, tall);
    // The arrow lies inside the field. Ext would measure the field instead,
    // which gives 0 in a tab that is not visible yet.
    SYNO.ux.ComboBox = Ext.extend(Ext.form.ComboBox, {
        height: 28,
        getTriggerWidth: function () { return 0; },
        onResize: function (w, h) {
            SYNO.ux.ComboBox.superclass.onResize.call(this, w, h);
            if (Ext.isNumber(w)) this.wrap.setWidth(w);
            this.el.setStyle("width", "100%");
        }
    });
    SYNO.ux.Checkbox = Ext.extend(Ext.form.Checkbox, {});
    SYNO.ux.FieldSet = Ext.extend(Ext.form.FieldSet, {});
    SYNO.ux.FormPanel = Ext.extend(Ext.form.FormPanel, {});
    SYNO.ux.TabPanel = Ext.extend(Ext.TabPanel, {});
    SYNO.ux.GridPanel = Ext.extend(Ext.grid.GridPanel, {});
    SYNO.ux.PagingToolbar = Ext.extend(Ext.PagingToolbar, {
        beforePageText: _TT("", "container", "page"),
        afterPageText: _TT("", "container", "page_of")
    });
    SYNO.ux.Menu = Ext.extend(Ext.menu.Menu, {});
    SYNO.ux.Window = Ext.extend(Ext.Window, {
        shadow: false, constrainHeader: true,
        // Never larger than the browser window
        initComponent: function () {
            var view = Ext.getBody().getViewSize();
            if (this.width) this.width = Math.min(this.width, view.width - 16);
            if (this.height) this.height = Math.min(this.height, view.height - 16);
            SYNO.ux.Window.superclass.initComponent.call(this);
        }
    });
    var xtypes = { button: "Button", textfield: "TextField", textfilter: "TextFilter", numberfield: "NumberField",
                   combobox: "ComboBox", checkbox: "Checkbox", fieldset: "FieldSet", formpanel: "FormPanel",
                   tabpanel: "TabPanel", gridpanel: "GridPanel", paging: "PagingToolbar", menu: "Menu" };
    Ext.iterate(xtypes, function (x, cls) { Ext.reg("syno_" + x, SYNO.ux[cls]); });
})();

// --- SYNO.SDS: app and windows ---
SYNO.SDS.ModalWindow = Ext.extend(SYNO.ux.Window, { modal: true });

SYNO.SDS.AppInstance = Ext.extend(Ext.util.Observable, {
    constructor: function (config) {
        Ext.apply(this, config);
        SYNO.SDS.AppInstance.superclass.constructor.call(this);
    },
    openWindow: function (name, config) {
        var cls = name.split(".").reduce(function (o, k) { return o[k]; }, window);
        return new cls(config);
    }
});

// The app window fills the browser window, below a bar with the log-out link
SYNO.SDS.AppWindow = Ext.extend(Ext.Viewport, {
    constructor: function (config) {
        var bar = new Ext.BoxComponent({
            region: "north", height: 48,
            autoEl: { tag: "div", cls: "ics-topbar", html:
                '<img src="/webman/3rdparty/iCloudSync/images/icon_64.png" alt="">' +
                '<span class="ics-topbar-title">' + Ext.util.Format.htmlEncode(config.title) + '</span>' +
                '<span class="ics-topbar-user">' + Ext.util.Format.htmlEncode(ICS_ENV.user) + '</span>' +
                '<a href="#" class="ics-logout">' + Ext.util.Format.htmlEncode(_TT("", "container", "logout")) + '</a>' },
            listeners: { afterrender: function (c) {
                c.el.child(".ics-logout").on("click", function (e) {
                    e.preventDefault();
                    Ext.Ajax.request({ url: "/auth/logout", method: "POST", params: {},
                                       callback: function () { location.reload(); } });
                });
            } }
        });
        SYNO.SDS.AppWindow.superclass.constructor.call(this, {
            layout: "border", items: [bar].concat(config.items)
        });
    },
    getMsgBox: function () {
        return {
            confirmDelete: function (title, msg, fn) {
                SYNO.SDS.iCloudSync._showDialog({
                    title: title, msg: msg, level: "warning",
                    buttons: [{ text: _TT("", "common", "cancel"), choice: "no" },
                              { text: _TT("", "common", "delete"), danger: true, choice: "yes" }],
                    onClick: fn
                });
            }
        };
    }
});

// --- Folder chooser: the NAS folders mounted into the container ---
SYNO.SDS.Utils.FileChooser.Chooser = Ext.extend(SYNO.SDS.ModalWindow, {
    width: 480, height: 480, layout: "fit", buttonAlign: "left",

    initComponent: function () {
        var self = this, t = function (k) { return _TT("", "container", k); };
        this.addEvents("choose");
        this.tree = new Ext.tree.TreePanel({
            autoScroll: true, border: false, useArrows: true, animate: false, rootVisible: false,
            root: new Ext.tree.AsyncTreeNode({ id: "/", expanded: true }),
            loader: new Ext.tree.TreeLoader({ load: function (node, cb, scope) { self._load(node, cb, scope); } })
        });
        this.tree.getSelectionModel().on("selectionchange", function (sm, node) {
            var ok = !!node && node.attributes.writable;
            self.okBtn.setDisabled(!ok);
            self.newBtn.setDisabled(!ok);
        });
        this.newBtn = new SYNO.ux.Button({ text: t("new_folder"), disabled: true, handler: function () { self._create(); } });
        this.okBtn = new SYNO.ux.Button({ text: t("choose"), btnStyle: "blue", disabled: true, handler: function () {
            self.fireEvent("choose", self, { path: self.tree.getSelectionModel().getSelectedNode().id });
        } });
        this.items = [this.tree];
        this.fbar = { items: [this.newBtn, "->",
            new SYNO.ux.Button({ text: _TT("", "common", "cancel"), handler: function () { self.close(); } }), this.okBtn] };
        SYNO.SDS.Utils.FileChooser.Chooser.superclass.initComponent.call(this);
    },

    open: function () { this.show(); },

    _request: function (params, cb) {
        Ext.Ajax.request({ url: "/folders", method: "POST", params: params, callback: function (o, ok, r) {
            var res = {};
            try { res = Ext.decode(r.responseText); } catch (e) {}
            cb(res.success ? res.data : null, res.error);
        } });
    },

    _load: function (node, cb, scope) {
        var self = this;
        this._request({ path: node.isRoot ? "" : node.id }, function (data) {
            if (self.isDestroyed) return;
            ((data && data.folders) || []).forEach(function (f) {
                node.appendChild(new Ext.tree.AsyncTreeNode({
                    id: f.path, writable: f.writable, disabled: !f.writable && !node.isRoot,
                    // Mounted folders with their full path, to tell volumes apart
                    text: Ext.util.Format.htmlEncode(node.isRoot ? f.path : f.name), loader: self.tree.loader
                }));
            });
            if (node.isRoot && data && !data.folders.length) {
                self.tree.body.update('<div class="ics-chooser-empty">' + _TT("", "container", "no_mounts") + '</div>');
                return;
            }
            cb.call(scope || node, node);
        });
    },

    _create: function () {
        var self = this, parent = this.tree.getSelectionModel().getSelectedNode();
        SYNO.SDS.iCloudSync._prompt({ title: _TT("", "container", "new_folder"), label: _TT("", "container", "folder_name") },
            function (name) {
                self._request({ action: "create", path: parent.id, name: name }, function (data, error) {
                    if (!data) {
                        SYNO.SDS.iCloudSync._showMsg(_TT("", "common", "error"),
                            _TT("", "container", error === "exists" ? "folder_exists" : "folder_denied"), "error");
                        return;
                    }
                    parent.reload(function () {
                        var made = parent.findChild("id", data.path);
                        if (made) made.select();
                    });
                });
            });
    }
});

// DSM's own web API does not exist here
SYNO.API.Request = function (options) {
    options.callback.call(options.scope || window, false, {});
};

// Session ended (logged out elsewhere, expired): back to the login page
Ext.Ajax.on("requestexception", function (conn, response) {
    if (response.status === 401) location.reload();
});
