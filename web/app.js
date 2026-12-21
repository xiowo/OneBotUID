(function () {
    'use strict';

    var SDK = window.GsHubPlugin;
    var API_BASE = '/api/onebotuid';
    var REFRESH_MS = 8000;
    var THEME_KEY = 'onebotuid.theme';

    var state = {
        bots: [],
        requests: [],
        config: {},
        total: 0,
        filters: { bot: '', kind: '', status: 'pending' },
        busy: false,
        acting: false,
    };

    var $ = function (id) { return document.getElementById(id); };

    function on(id, type, handler) {
        var el = $(id);
        if (el) el.addEventListener(type, handler);
    }

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function token() {
        if (SDK && SDK.token) return SDK.token;
        try {
            return localStorage.getItem('auth_token') || localStorage.getItem('token') || '';
        } catch (err) {
            return '';
        }
    }

    function request(path, options) {
        var opts = options || {};
        var headers = Object.assign({}, opts.headers || {});
        var auth = token();
        if (auth && !headers.Authorization) headers.Authorization = 'Bearer ' + auth;
        return fetch(API_BASE + path, Object.assign({}, opts, {
            headers: headers,
            credentials: 'same-origin',
        })).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (body) {
                if (response.status === 401) throw new Error('未授权，请先在 WebConsole 登录');
                if (!response.ok || body.status !== 0) {
                    throw new Error(body.msg || '请求失败（' + response.status + '）');
                }
                return body.data;
            });
        });
    }

    function call(path, options) {
        var opts = Object.assign({}, options || {});
        if (opts.body && !opts.headers) opts.headers = { 'Content-Type': 'application/json' };
        return SDK && SDK.api ? SDK.api(API_BASE + path, opts) : request(path, opts);
    }

    function showToast(text, isError) {
        var el = $('toast');
        el.textContent = text || '';
        el.classList.toggle('error', Boolean(isError));
        el.classList.add('show');
        clearTimeout(showToast.timer);
        showToast.timer = setTimeout(function () { el.classList.remove('show'); }, 2800);
    }

    var confirmResolve = null;

    function askConfirm(title, message, confirmText) {
        $('confirmTitle').textContent = title;
        $('confirmText').textContent = message;
        $('confirmOk').textContent = confirmText;
        $('confirmMask').hidden = false;
        $('confirmOk').focus();
        return new Promise(function (resolve) { confirmResolve = resolve; });
    }

    function closeConfirm(result) {
        if ($('confirmMask').hidden) return;
        $('confirmMask').hidden = true;
        var resolve = confirmResolve;
        confirmResolve = null;
        if (resolve) resolve(result);
    }

    on('confirmOk', 'click', function () { closeConfirm(true); });
    on('confirmCancel', 'click', function () { closeConfirm(false); });
    on('confirmMask', 'click', function (event) {
        if (event.target === $('confirmMask')) closeConfirm(false);
    });
    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') closeConfirm(false);
    });

    function queryString() {
        var f = state.filters;
        var params = new URLSearchParams();
        if (f.bot) params.set('bot', f.bot);
        if (f.kind === 'friend') {
            params.set('kind', 'friend');
        } else if (f.kind === 'invite') {
            params.set('kind', 'group');
            params.set('sub_type', 'invite');
        }
        if (f.status) params.set('status', f.status);
        return params.toString();
    }

    var botMenuHtml = '';

    function renderBotOptions() {
        var current = state.filters.bot || '';
        var known = {};
        var options = [{ value: '', text: '全部 Bot' }];
        state.bots.forEach(function (bot) {
            var id = String(bot.self_id || '');
            if (!id || known[id]) return;
            known[id] = true;
            var text = (bot.label || '未命名连接') + ' · ' + id + (bot.online ? '（在线）' : '（离线）');
            options.push({ value: id, text: text });
        });
        if (current && !known[current]) current = '';
        state.filters.bot = current;
        var active = options.filter(function (item) { return item.value === current; })[0] || options[0];
        $('botFilterValue').textContent = active.text;
        var html = options.map(function (item) {
            var selected = item.value === current;
            return '<button class="ob-option' + (selected ? ' selected' : '') + '" type="button" role="option" aria-selected="'
                + selected + '" data-value="' + escapeHtml(item.value) + '">' + escapeHtml(item.text) + '</button>';
        }).join('');
        if (html !== botMenuHtml) {
            $('botFilterMenu').innerHTML = html;
            botMenuHtml = html;
        }
    }

    function renderHint() {
        var cfg = state.config || {};
        var friend = cfg.auto_approve_friend ? '开启' : '关闭（默认）';
        var master = cfg.auto_approve_master_invite ? '开启' : '关闭';
        var masters = Number(cfg.master_count || 0);
        var extra = masters
            ? '已配置 ' + masters + ' 位主人'
            : '<strong>核心 masters 尚未配置，主人邀请不会自动同意</strong>';
        $('configHint').innerHTML = '自动同意好友申请：<strong>' + friend + '</strong>　·　'
            + '主人邀请入群自动同意：<strong>' + master + '</strong>（' + extra + '）';
    }

    function typeInfo(row) {
        if (row.kind === 'friend') return { label: '好友申请', badge: '好友申请' };
        return { label: '入群邀请', badge: '邀请 Bot 入群' };
    }

    var STATUS_TEXT = {
        pending: '待处理',
        approved: '已同意',
        rejected: '已拒绝',
        failed: '处理失败',
    };

    function avatarUrl(row) {
        if (row.kind === 'friend' && /^\d+$/.test(String(row.user_id || ''))) {
            return 'https://q1.qlogo.cn/g?b=qq&nk=' + encodeURIComponent(row.user_id) + '&s=100';
        }
        if (/^\d+$/.test(String(row.group_id || ''))) {
            return 'https://p.qlogo.cn/gh/' + encodeURIComponent(row.group_id)
                + '/' + encodeURIComponent(row.group_id) + '/100';
        }
        return '';
    }

    function renderCard(row) {
        var info = typeInfo(row);
        var status = STATUS_TEXT[row.status] || row.status;
        var url = avatarUrl(row);
        var avatar = url
            ? '<img class="req-avatar" data-fallback="' + escapeHtml(info.label.charAt(0)) + '" src="'
                + escapeHtml(url) + '" alt="">'
            : '<div class="req-avatar fallback">' + escapeHtml(info.label.charAt(0)) + '</div>';
        var html = '<article class="request-card">' + avatar + '<div class="req-main">';
        html += '<div class="req-head"><span class="req-title">' + escapeHtml(info.label) + '</span>'
            + '<span class="badge type">' + escapeHtml(info.badge) + '</span>'
            + '<span class="badge ' + escapeHtml(row.status) + '">' + escapeHtml(status) + '</span>';
        if (row.bot_label) {
            html += '<span class="badge bot">' + escapeHtml(row.bot_label) + '</span>';
        }
        html += '</div>';

        html += '<div class="req-meta">'
            + '<span>申请人 <b>' + escapeHtml(row.user_id || '-') + '</b></span>'
            + '<span>Bot <b>' + escapeHtml(row.bot_self_id || '未识别') + '</b></span>';
        if (row.group_id) html += '<span>群 <b>' + escapeHtml(row.group_id) + '</b></span>';
        html += '<span>时间 <b>' + escapeHtml(row.time_text || '-') + '</b></span>';
        if (row.handled_by) {
            html += '<span>处理方式 <b>' + (row.handled_by === 'auto' ? '自动' : '手动') + '</b></span>';
        }
        html += '</div>';

        var comment = String(row.comment || '').trim();
        if (comment) {
            html += '<p class="req-comment">' + escapeHtml(comment) + '</p>';
        }
        if (row.note) {
            html += '<p class="req-note ' + (row.status === 'failed' ? 'error' : '') + '">'
                + escapeHtml(row.note) + '</p>';
        }
        if (row.expired) {
            html += '<p class="req-note warn">这条申请已放置较久，审批凭证可能失效；如果同意失败，请在 QQ 里手动处理。</p>';
        }
        html += '</div><div class="req-actions">';
        if (row.status === 'pending' || row.status === 'failed') {
            html += '<button class="btn success" type="button" data-action="approve" data-id="'
                + escapeHtml(row.id) + '">同意</button>'
                + '<button class="btn danger" type="button" data-action="reject" data-id="'
                + escapeHtml(row.id) + '">拒绝</button>';
        }
        html += '<button class="btn subtle" type="button" data-action="delete" data-id="'
            + escapeHtml(row.id) + '" title="删除这条记录">✕</button>';
        html += '</div></article>';
        return html;
    }

    function bindAvatarFallback() {
        var images = $('requestList').querySelectorAll('img[data-fallback]');
        Array.prototype.forEach.call(images, function (img) {
            img.addEventListener('error', function () {
                var fallback = document.createElement('div');
                fallback.className = 'req-avatar fallback';
                fallback.textContent = img.getAttribute('data-fallback') || '?';
                if (img.parentNode) img.parentNode.replaceChild(fallback, img);
            });
        });
    }

    function render() {
        renderBotOptions();
        renderHint();
        var list = $('requestList');
        if (!state.requests.length) {
            var text = state.filters.status === 'pending' ? '当前筛选下没有待处理的申请' : '当前筛选下没有申请记录';
            list.innerHTML = '<div class="empty">' + escapeHtml(text) + '</div>';
        } else {
            list.innerHTML = state.requests.map(renderCard).join('');
            bindAvatarFallback();
        }
        $('requestCount').textContent = state.requests.length + ' 条';
        $('footerStatus').textContent = '共 ' + state.total + ' 条记录';
    }

    async function load(silent) {
        if (state.busy || state.acting) return;
        state.busy = true;
        $('requestList').setAttribute('aria-busy', 'true');
        try {
            var data = await call('/requests?' + queryString());
            state.requests = data.requests || [];
            state.bots = data.bots || [];
            state.config = data.config || {};
            state.total = Number(data.total || 0);
            render();
        } catch (err) {
            var message = err && err.message ? err.message : '读取失败';
            if (!silent) {
                $('requestList').innerHTML = '<div class="empty">读取失败：' + escapeHtml(message) + '</div>';
            }
            showToast(message, true);
        } finally {
            state.busy = false;
            $('requestList').setAttribute('aria-busy', 'false');
        }
    }

    async function act(action, id) {
        if (state.acting) return;
        if (action === 'delete' && !(await askConfirm('删除申请记录', '删除这条申请记录？删除后无法恢复。', '删除'))) return;
        state.acting = true;
        var path = '/requests/' + encodeURIComponent(id);
        var opts;
        if (action === 'delete') {
            opts = { method: 'DELETE' };
        } else {
            path += '/' + action;
            opts = { method: 'POST', body: '{}', headers: { 'Content-Type': 'application/json' } };
        }
        try {
            var data = await call(path, opts);
            var text = action === 'approve' ? '已同意' : action === 'reject' ? '已拒绝' : '已删除';
            showToast(data && data.note ? text + '：' + data.note : text);
            state.acting = false;
            await load(true);
        } catch (err) {
            state.acting = false;
            showToast(err && err.message ? err.message : '操作失败', true);
            await load(true);
        }
    }

    on('requestList', 'click', function (event) {
        var btn = event.target.closest('button[data-action]');
        if (!btn) return;
        act(btn.getAttribute('data-action'), btn.getAttribute('data-id'));
    });

    function setBotMenu(open) {
        $('botFilter').classList.toggle('open', open);
        $('botFilter').setAttribute('aria-expanded', String(open));
    }

    on('botFilter', 'click', function (event) {
        var option = event.target.closest('button[data-value]');
        if (option) {
            setBotMenu(false);
            state.filters.bot = option.getAttribute('data-value') || '';
            load();
            return;
        }
        setBotMenu(!$('botFilter').classList.contains('open'));
    });

    on('botFilter', 'keydown', function (event) {
        if (event.key === 'Escape') {
            setBotMenu(false);
        } else if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            setBotMenu(!$('botFilter').classList.contains('open'));
        }
    });

    document.addEventListener('click', function (event) {
        if (!event.target.closest('#botFilter')) setBotMenu(false);
    });

    on('kindFilter', 'click', function (event) {
        var btn = event.target.closest('button[data-kind]');
        if (!btn) return;
        state.filters.kind = btn.getAttribute('data-kind');
        setActive('kindFilter', btn);
        load();
    });

    on('statusFilter', 'click', function (event) {
        var btn = event.target.closest('button[data-status]');
        if (!btn) return;
        state.filters.status = btn.getAttribute('data-status');
        setActive('statusFilter', btn);
        load();
    });

    function setActive(container, active) {
        var buttons = $(container).querySelectorAll('button');
        Array.prototype.forEach.call(buttons, function (item) {
            var isActive = item === active;
            item.classList.toggle('active', isActive);
            item.setAttribute('aria-pressed', String(isActive));
        });
    }

    on('refreshBtn', 'click', function () { load(); });

    on('clearBtn', 'click', async function () {
        if (!(await askConfirm('清理已处理记录', '清理所有已处理（已同意 / 已拒绝 / 失败）的记录？', '清理'))) return;
        try {
            var data = await call('/requests/clear', {
                method: 'POST',
                body: '{}',
                headers: { 'Content-Type': 'application/json' },
            });
            showToast('已清理 ' + (data.removed || 0) + ' 条记录');
            await load(true);
        } catch (err) {
            showToast(err && err.message ? err.message : '清理失败', true);
        }
    });

    setInterval(function () {
        if (!$('autoRefresh').checked || document.visibilityState !== 'visible') return;
        load(true);
    }, REFRESH_MS);

    var themeMode = 'global';
    try {
        var saved = localStorage.getItem(THEME_KEY);
        if (saved === 'light' || saved === 'dark') themeMode = saved;
    } catch (err) {
        themeMode = 'global';
    }

    function applyTheme() {
        var mode = themeMode === 'global' ? (SDK ? SDK.theme : 'light') : themeMode;
        document.documentElement.classList.toggle('dark', mode === 'dark');
        document.documentElement.dataset.theme = mode;
    }

    $('themeSelect').value = themeMode;
    on('themeSelect', 'change', function (event) {
        themeMode = event.target.value;
        applyTheme();
        try { localStorage.setItem(THEME_KEY, themeMode); } catch (err) { /* 忽略 */ }
    });

    if (SDK && SDK.onTheme) SDK.onTheme(applyTheme);
    applyTheme();

    function boot() { load(); }
    if (SDK && SDK.ready) SDK.ready.then(boot, boot);
    else boot();
})();
