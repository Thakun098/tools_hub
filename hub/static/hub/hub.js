'use strict';

// ── State ────────────────────────────────────────────────────────
let plugins = [];
let toastTimer;

// ── DOM helpers ──────────────────────────────────────────────────
const $ = id => document.getElementById(id);

function showToast(message) {
    $('toast-message').textContent = message;
    $('toast').classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => $('toast').classList.remove('show'), 2600);
}

// ── Theme ────────────────────────────────────────────────────────
const themeNames = ['terminal', 'editorial'];
const themeNotes = { terminal: 'Focused, compact, keyboard-friendly', editorial: 'Calm, considered, content-led' };
const themeButtons = [...document.querySelectorAll('[data-theme-choice]')];

function setTheme(theme) {
    document.body.dataset.theme = theme;
    themeButtons.forEach(btn => btn.classList.toggle('active', btn.dataset.themeChoice === theme));
    $('theme-note').textContent = themeNotes[theme];
    localStorage.setItem('tools-hub-theme', theme);
}

themeButtons.forEach(btn => btn.addEventListener('click', () => setTheme(btn.dataset.themeChoice)));
$('theme-cycle').addEventListener('click', () => {
    const next = themeNames[(themeNames.indexOf(document.body.dataset.theme) + 1) % themeNames.length];
    setTheme(next); showToast('Switched to ' + next + ' theme');
});

// ── Search ───────────────────────────────────────────────────────
const search = $('search');
search.addEventListener('input', () => {
    const query = search.value.trim().toLowerCase();
    const rows = [...document.querySelectorAll('.tool-row')];
    let visible = 0;
    rows.forEach(row => {
        const match = (row.dataset.tool || '').includes(query);
        row.style.display = match ? '' : 'none';
        if (match) visible++;
    });
    $('empty-state').style.display = visible ? 'none' : 'block';
});

// ── Nav tabs ─────────────────────────────────────────────────────
document.querySelectorAll('.nav-button[data-tab]').forEach(button => {
    button.addEventListener('click', () => {
        document.querySelectorAll('.nav-button[data-tab]').forEach(b => b.classList.remove('active'));
        button.classList.add('active');
        $('crumb-label').textContent = button.querySelector('span')?.textContent || button.dataset.tab;
    });
});

// ── Plugin rendering ─────────────────────────────────────────────
const ICON_GRADIENTS = {
    free_srt: 'linear-gradient(135deg,#ee725d,#c83251)',
    free_tts: 'linear-gradient(135deg,#2cc6ae,#167b90)',
};
const ICON_FALLBACK = 'linear-gradient(135deg,#7d67ff,#3d22ae)';

function pluginShortName(name) {
    // Create 2-3 letter abbreviation from name
    return name.split(/\s+/).map(w => w[0]).join('').toUpperCase().slice(0, 3);
}

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function pluginTags(plugin) {
    if (plugin.loaded) return [el('span', 'tag green', 'Installed'), el('span', 'tag', `v${plugin.version}`)];
    if (plugin.error) return [el('span', 'tag danger', 'Error')];
    return [el('span', 'tag', `v${plugin.version}`)];
}

function pluginAction(plugin) {
    if (plugin.loaded) {
        const button = el('button', 'button small ghost', 'Launch');
        button.addEventListener('click', () => {
            showToast(`Launching ${plugin.name}…`);
            setTimeout(() => { window.location.href = `${plugin.url_prefix}/`; }, 300);
        });
        return button;
    }
    const button = el('button', 'button small', plugin.error ? 'Error' : 'Not available');
    button.disabled = true;
    return button;
}

function pluginErrorDetails(plugin) {
    const details = el('details', 'tool-error');
    details.append(el('summary', '', plugin.error), el('pre', '', plugin.error_detail || plugin.error));
    return details;
}

function renderPlugins(list) {
    const container = $('tool-list');
    container.replaceChildren();
    $('nav-library-count').textContent = String(list.length);
    if (!list.length) {
        $('empty-state').style.display = 'block';
        $('panel-meta').textContent = 'No plugins installed yet. Use “Install a plugin” to add one.';
        return;
    }
    $('empty-state').style.display = 'none';
    const installed = list.filter(p => p.loaded).length;
    const failed = list.filter(p => p.error).length;
    $('panel-meta').textContent = `${list.length} programs · ${installed} ready` + (failed ? ` · ${failed} failed to load` : '');

    list.forEach(plugin => {
        const row = el('article', 'tool-row');
        row.dataset.tool = plugin.name.toLowerCase();
        row.dataset.installed = String(plugin.loaded);

        const icon = el('div', 'tool-icon', plugin.icon || pluginShortName(plugin.name));
        icon.style.background = ICON_GRADIENTS[plugin.id] || ICON_FALLBACK;

        const info = el('div', 'tool-info');
        const tags = el('div', 'tool-tags');
        tags.append(...pluginTags(plugin));
        info.append(el('div', 'tool-name', plugin.name), el('div', 'tool-desc', plugin.description), tags);
        if (plugin.error) info.append(pluginErrorDetails(plugin));

        const actions = el('div', 'tool-actions');
        actions.append(el('div', 'status', plugin.loaded ? 'Ready' : (plugin.error ? 'Failed' : 'Available')), pluginAction(plugin));

        row.append(icon, info, actions);
        container.appendChild(row);
    });
}

// ── Plugin install ───────────────────────────────────────────────
const installForm = $('install-form');
installForm.addEventListener('submit', async event => {
    event.preventDefault();
    const file = $('install-file').files[0];
    const status = $('install-status');
    if (!file) { status.textContent = 'Choose a plugin ZIP first.'; return; }
    const body = new FormData();
    body.append('package', file);
    const button = $('install-submit');
    button.disabled = true;
    status.textContent = `Installing ${file.name}…`;
    try {
        const response = await fetch('/api/hub/plugins/install', { method: 'POST', body, headers: { 'X-Tools-Hub': '1' } });
        const result = await response.json().catch(() => ({ error: `Install failed (HTTP ${response.status})` }));
        if (!response.ok) throw new Error(result.error);
        status.textContent = `Installed ${result.name} v${result.version}. Restart Tools Hub to load it.`;
        $('restart-hub').hidden = false;
        installForm.reset();
        showToast(`${result.name} installed`);
    } catch (error) {
        status.textContent = error.message;
    } finally {
        button.disabled = false;
    }
});

// ── Fetch plugins from Hub API ───────────────────────────────────
async function fetchPlugins() {
    try {
        const response = await fetch('/api/hub/plugins');
        if (!response.ok) throw new Error('Failed to load plugins');
        plugins = await response.json();
        renderPlugins(plugins);
    } catch (error) {
        console.error('[hub]', error);
        $('panel-meta').textContent = 'Could not load plugin list';
        showToast('Failed to load plugins');
    }
}

$('restart-hub').addEventListener('click', async () => {
    if (!confirm('Restart Tools Hub now? Unsaved work in open tool pages may be lost.')) return;
    const status = $('install-status');
    $('restart-hub').disabled = true;
    try {
        const response = await fetch('/api/hub/restart', { method: 'POST', headers: { 'X-Tools-Hub': '1' } });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.error || `Restart failed (HTTP ${response.status})`);
        status.textContent = 'Restarting Tools Hub…';
        for (let attempt = 0; attempt < 60; attempt++) {
            await new Promise(resolve => setTimeout(resolve, 500));
            try {
                const health = await (await fetch('/api/hub/health', { cache: 'no-store' })).json();
                if (health.app === 'tools-hub' && health.instance_id !== result.instance_id) { window.location.reload(); return; }
            } catch (_) { /* server is still coming back */ }
        }
        throw new Error('Tools Hub did not come back. Start it again from ToolsHub.exe.');
    } catch (error) {
        status.textContent = error.message;
        $('restart-hub').disabled = false;
    }
});

// ── Init ─────────────────────────────────────────────────────────
(function init() {
    // Restore saved theme
    const saved = localStorage.getItem('tools-hub-theme');
    if (saved && themeNames.includes(saved)) setTheme(saved);

    // Load plugins
    fetchPlugins();
})();
