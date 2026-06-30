// app.js
// Research Assistant WebUI Controller

(function() {
    let socket = null;
    let reconnectTimeout = null;
    let reconnectDelay = 1000;
    const maxReconnectDelay = 16000;
    const MAX_CONVERSATIONS = 50;

    let conversations = JSON.parse(localStorage.getItem('research_conversations') || '{}');
    let activeConversationId = localStorage.getItem('active_conversation_id') || null;
    let currentPath = '';
    let pendingFiles = [];
    let isUploading = false;
    let botNetworkInterval = null;
    let memoryFilesState = {};
    let skillsCatalogData = null;
    let currentLogsData = [];
    let activePopup = null;
    let observedSessions = {};

    // Settings (persisted in localStorage)
    const defaultSettings = { lightTheme: false, researchModeDefault: true, injectContext: true, appDisplayName: 'RESEARCH_ASSISTANT' };
    let settings = { ...defaultSettings };
    try {
        settings = { ...defaultSettings, ...JSON.parse(localStorage.getItem('webui_settings') || '{}') };
    } catch (e) { /* corrupted settings: fall back to defaults */ }

    function saveSettings() {
        localStorage.setItem('webui_settings', JSON.stringify(settings));
    }

    function closeActivePopup() {
        if (activePopup) {
            activePopup.remove();
            activePopup = null;
        }
    }

    // ---------------------------------------------------------
    // Custom Zine Dropdown — replaces native <select> with a
    // brutalist parchment overlay (square corners, offset shadow).
    // The native <select> stays in the DOM (hidden) as the value
    // source of truth, so existing .value reads keep working.
    // ---------------------------------------------------------
    let openZineMenu = null;

    function closeOpenZineMenu() {
        if (openZineMenu) {
            openZineMenu.menu.remove();
            openZineMenu.trigger.classList.remove('open');
            openZineMenu.trigger.setAttribute('aria-expanded', 'false');
            openZineMenu = null;
        }
    }
    document.addEventListener('click', closeOpenZineMenu);
    window.addEventListener('resize', closeOpenZineMenu);
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeOpenZineMenu(); });

    function buildZineDropdown(select) {
        if (!select || select.dataset.zineMounted === '1') return;
        select.dataset.zineMounted = '1';
        const direction = select.getAttribute('data-zine-dropdown') || 'down';
        const isChannelSelect = select.id === 'chat-channel-select';

        const wrap = document.createElement('div');
        wrap.className = 'zine-dropdown';
        select.parentNode.insertBefore(wrap, select);
        wrap.appendChild(select);
        select.classList.add('zine-select-hidden');

        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'zine-dropdown-trigger';
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');
        if (select.getAttribute('aria-label')) {
            trigger.setAttribute('aria-label', select.getAttribute('aria-label'));
        }

        let triggerAvatar = null;
        if (isChannelSelect) {
            triggerAvatar = document.createElement('div');
            triggerAvatar.className = 'bot-avatar select-avatar';
            trigger.appendChild(triggerAvatar);
        }

        const label = document.createElement('span');
        label.className = 'zine-dropdown-label';
        const caret = document.createElement('span');
        caret.className = 'zine-dropdown-caret';
        caret.textContent = '▾';
        trigger.appendChild(label);
        trigger.appendChild(caret);
        wrap.appendChild(trigger);

        function syncLabel() {
            const opt = select.options[select.selectedIndex];
            label.textContent = opt ? opt.textContent : '';
            if (isChannelSelect && triggerAvatar && opt) {
                renderAvatarInto(triggerAvatar, opt.value);
            }
        }
        syncLabel();

        function openMenu() {
            closeOpenZineMenu();
            closeActivePopup();
            const menu = document.createElement('div');
            menu.className = 'zine-dropdown-menu';
            menu.setAttribute('role', 'listbox');
            Array.from(select.options).forEach((opt, i) => {
                const item = document.createElement('button');
                item.type = 'button';
                item.className = 'zine-dropdown-item' + (i === select.selectedIndex ? ' selected' : '');
                item.setAttribute('role', 'option');
                
                if (isChannelSelect) {
                    const itemAvatar = document.createElement('div');
                    itemAvatar.className = 'bot-avatar select-avatar';
                    renderAvatarInto(itemAvatar, opt.value);
                    item.appendChild(itemAvatar);
                }

                const itemText = document.createElement('span');
                itemText.textContent = opt.textContent;
                item.appendChild(itemText);

                if (opt.disabled) item.disabled = true;
                item.addEventListener('click', (e) => {
                    e.stopPropagation();
                    if (opt.disabled) return;
                    if (select.selectedIndex !== i) {
                        select.selectedIndex = i;
                        select.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                    syncLabel();
                    closeOpenZineMenu();
                });
                menu.appendChild(item);
            });

            // Position as a fixed overlay anchored to the trigger so it escapes
            // any overflow:hidden ancestor (the chat input row clips otherwise).
            const rect = trigger.getBoundingClientRect();
            menu.style.position = 'fixed';
            menu.style.minWidth = `${Math.max(rect.width, 140)}px`;
            menu.style.left = `${rect.left}px`;
            document.body.appendChild(menu);
            const menuH = menu.offsetHeight;
            const wantsUp = direction === 'up' || (rect.bottom + menuH + 8 > window.innerHeight);
            if (wantsUp) {
                menu.style.top = `${Math.max(8, rect.top - menuH - 6)}px`;
                menu.classList.add('drop-up');
            } else {
                menu.style.top = `${rect.bottom + 6}px`;
            }
            // Clamp horizontally within the viewport.
            const overflowRight = (rect.left + menu.offsetWidth) - (window.innerWidth - 8);
            if (overflowRight > 0) menu.style.left = `${Math.max(8, rect.left - overflowRight)}px`;

            trigger.classList.add('open');
            trigger.setAttribute('aria-expanded', 'true');
            openZineMenu = { menu, trigger };
        }

        trigger.addEventListener('click', (e) => {
            e.stopPropagation();
            if (openZineMenu && openZineMenu.trigger === trigger) {
                closeOpenZineMenu();
            } else {
                openMenu();
            }
        });

        // Keep the custom label in sync if the value is changed programmatically.
        select.addEventListener('change', syncLabel);
        select._zineSync = syncLabel;
    }

    function mountZineDropdowns(root) {
        (root || document).querySelectorAll('select[data-zine-dropdown]').forEach(buildZineDropdown);
    }

    // ---------------------------------------------------------
    // @mention autocomplete — pops a zine list of bot handles
    // when the user types "@" in the chat input.
    // ---------------------------------------------------------
    const MENTION_HANDLES = [
        { handle: '@minkook', name: 'IM MINKOOK', role: 'GATEWAY', aliases: ['@minkook', '@gateway'] },
        { handle: '@fashion', name: 'FASHION', role: 'OPENCLAW', aliases: ['@fashion', '@openclaw'] },
        { handle: '@bridge', name: 'ROKETPUNCHABLUU', role: 'BRIDGE', aliases: ['@bridge', '@roket'] }
    ];
    const mentionState = { open: false, el: null, items: [], index: 0, start: -1 };

    function closeMentionAutocomplete() {
        if (mentionState.el) mentionState.el.remove();
        mentionState.open = false;
        mentionState.el = null;
        mentionState.items = [];
        mentionState.index = 0;
        mentionState.start = -1;
    }

    // Find an "@token" immediately left of the caret (token = @ + word chars).
    function currentMentionToken() {
        const input = elements.chatInput;
        if (!input) return null;
        const caret = input.selectionStart;
        const text = input.value.slice(0, caret);
        const m = text.match(/(^|\s)(@[\w-]*)$/);
        if (!m) return null;
        const token = m[2];
        return { token, start: caret - token.length, end: caret };
    }

    function updateMentionAutocomplete() {
        const tok = currentMentionToken();
        if (!tok) { closeMentionAutocomplete(); return; }
        const q = tok.token.slice(1).toLowerCase();
        const matches = MENTION_HANDLES.filter(h =>
            !q || h.aliases.some(a => a.slice(1).startsWith(q)) || h.name.toLowerCase().includes(q)
        );
        if (!matches.length) { closeMentionAutocomplete(); return; }
        mentionState.items = matches;
        mentionState.start = tok.start;
        if (mentionState.index >= matches.length) mentionState.index = 0;
        renderMentionAutocomplete();
    }

    function renderMentionAutocomplete() {
        if (!mentionState.el) {
            const el = document.createElement('div');
            el.className = 'mention-autocomplete';
            document.body.appendChild(el);
            mentionState.el = el;
            mentionState.open = true;
        }
        const el = mentionState.el;
        el.innerHTML = '';
        mentionState.items.forEach((h, i) => {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'mention-item' + (i === mentionState.index ? ' active' : '');
            item.innerHTML = `<span class="mention-handle">${h.handle}</span><span class="mention-name">${h.name} · ${h.role}</span>`;
            item.addEventListener('mousedown', (e) => { e.preventDefault(); insertMention(i); });
            el.appendChild(item);
        });
        // Anchor the popup directly above the chat input row.
        const row = elements.chatInputForm || elements.chatInput;
        const rect = row.getBoundingClientRect();
        el.style.position = 'fixed';
        el.style.left = `${rect.left}px`;
        el.style.minWidth = `${Math.min(rect.width, 320)}px`;
        const h = el.offsetHeight;
        el.style.top = `${Math.max(8, rect.top - h - 6)}px`;
    }

    function insertMention(i) {
        const input = elements.chatInput;
        const h = mentionState.items[i];
        if (!input || !h) return;
        const caret = input.selectionStart;
        const before = input.value.slice(0, mentionState.start);
        const after = input.value.slice(caret);
        const insertText = h.handle + ' ';
        input.value = before + insertText + after;
        const newCaret = (before + insertText).length;
        input.setSelectionRange(newCaret, newCaret);
        closeMentionAutocomplete();
        input.focus();
    }

    // Returns true if it consumed the key (caller should stop).
    function handleMentionKeydown(e) {
        if (!mentionState.open) return false;
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            mentionState.index = (mentionState.index + 1) % mentionState.items.length;
            renderMentionAutocomplete();
            return true;
        }
        if (e.key === 'ArrowUp') {
            e.preventDefault();
            mentionState.index = (mentionState.index - 1 + mentionState.items.length) % mentionState.items.length;
            renderMentionAutocomplete();
            return true;
        }
        if (e.key === 'Enter' || e.key === 'Tab') {
            e.preventDefault();
            insertMention(mentionState.index);
            return true;
        }
        if (e.key === 'Escape') {
            e.preventDefault();
            closeMentionAutocomplete();
            return true;
        }
        return false;
    }

    // Analysis panels are hidden by default (CSS). "Collapsing" simply means
    // dropping the .analysis-open class on the wrapper(s).
    function closeAllAnalysis(except) {
        if (!elements.messagesContainer) return;
        elements.messagesContainer.querySelectorAll('.thinking-container-wrapper.analysis-open').forEach(w => {
            if (w !== except) w.classList.remove('analysis-open');
        });
    }

    // Back-compat alias: a new turn/hop just closes every open analysis panel.
    function collapseAllThinking() { closeAllAnalysis(); }

    document.addEventListener('click', closeActivePopup);
    // Click the reasoning chip/panel to toggle it open/closed inline. Marks it
    // user-toggled so the auto-expand logic stops overriding the user's choice.
    document.addEventListener('click', (e) => {
        const wrap = e.target.closest('.thinking-container-wrapper');
        if (!wrap) return;
        wrap.classList.toggle('analysis-open');
        wrap.dataset.userToggled = '1';
    });
    // Tapping anywhere outside an agent bubble / its menu collapses open analysis.
    document.addEventListener('click', (e) => {
        if (e.target.closest('.thinking-container-wrapper')) return;
        if (e.target.closest('.message-options-popup')) return;
        if (e.target.closest('.message-bubble-agent')) return;
        closeAllAnalysis();
    });

    function copyToClipboard(text) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text).catch(err => {
                console.warn('Modern clipboard API failed, trying fallback:', err);
                return copyToClipboardFallback(text);
            });
        }
        return copyToClipboardFallback(text);
    }

    function copyToClipboardFallback(text) {
        return new Promise((resolve, reject) => {
            try {
                const textArea = document.createElement('textarea');
                textArea.value = text;
                textArea.style.position = 'fixed';
                textArea.style.top = '0';
                textArea.style.left = '0';
                textArea.style.opacity = '0';
                document.body.appendChild(textArea);
                textArea.focus();
                textArea.select();
                const successful = document.execCommand('copy');
                document.body.removeChild(textArea);
                if (successful) {
                    resolve();
                } else {
                    reject(new Error('Fallback copy failed'));
                }
            } catch (err) {
                reject(err);
            }
        });
    }



    window.toggleMessageCollapse = function(btn) {
        const wrapper = btn.closest('.collapsible-message-wrapper');
        if (wrapper) {
            const content = wrapper.querySelector('.collapsible-message-content');
            if (content) {
                const isCollapsed = content.classList.contains('collapsed');
                content.classList.toggle('collapsed', !isCollapsed);
                btn.textContent = isCollapsed ? 'Show Less' : 'Show More';
            }
        }
    };

    function wrapCollapsibleContent(html, text, isUser) {
        const charLimit = 250;
        const lineLimit = 4;
        const lines = (text.match(/\n/g) || []).length + 1;
        const isLong = text.length > charLimit || lines > lineLimit;
        
        if (!isLong) {
            return `<div class="message-text-content">${html}</div>`;
        }
        
        return `
            <div class="collapsible-message-wrapper">
                <div class="collapsible-message-content collapsed">
                    <div class="message-text-content">${html}</div>
                </div>
                <button type="button" class="message-collapse-toggle zine-action-pill" onclick="toggleMessageCollapse(this)">Show More</button>
            </div>
        `;
    }

    function applyTheme() {
        // Legacy migration: old settings only have lightTheme; absent theme + lightTheme:false = dark
        const isDark = settings.theme === 'dark' || (!settings.theme && settings.lightTheme === false);
        document.body.classList.toggle('dark-mode', isDark);
        
        // Update highlight.js sheets
        const hljsLight = document.getElementById('hljs-light');
        const hljsDark = document.getElementById('hljs-dark');
        if (hljsLight && hljsDark) {
            hljsLight.disabled = isDark;
            hljsDark.disabled = !isDark;
        }
        
        // Update theme toggle button label
        const themeToggle = document.getElementById('theme-toggle');
        if (themeToggle) {
            themeToggle.textContent = isDark ? 'PARCHMENT' : 'SOOT_INK';
        }
        
        // Update browser theme-color meta tag
        const themeColorMeta = document.querySelector('meta[name="theme-color"]');
        if (themeColorMeta) {
            themeColorMeta.setAttribute('content', isDark ? '#1c1c1e' : '#f0ead8');
        }
    }

    function applyAppName() {
        const name = settings.appDisplayName || 'RESEARCH_ASSISTANT';
        document.title = `${name} Dashboard`;
        const titleText = document.getElementById('nav-title-text');
        if (titleText) {
            titleText.textContent = name;
        }
    }

    // UI Elements
    const elements = {
        statusIndicator: document.getElementById('status-indicator'),
        chatInputForm: document.getElementById('chat-input-form'),
        chatInput: document.getElementById('chat-input'),
        messagesContainer: document.getElementById('messages-container'),
        fileList: document.getElementById('file-list'),
        breadcrumbs: document.getElementById('breadcrumbs'),
        scaffoldingChips: null,
        sidebar: document.getElementById('sidebar'),
        menuBtn: document.getElementById('menu-btn'),
        closeSidebarBtn: document.getElementById('close-sidebar-btn'),
        filesToggleBtn: document.getElementById('files-toggle-btn'),
        opsPanel: document.getElementById('ops-panel'),
        historyList: document.getElementById('history-list'),
        sendBtn: document.getElementById('send-btn'),
        attachBtn: document.getElementById('attach-btn'),
        fileInput: document.getElementById('file-input'),
        fileBadges: document.getElementById('file-badges'),
        chatPanel: document.getElementById('chat-panel'),
        settingTheme: document.getElementById('setting-theme'),
        settingInjectContext: document.getElementById('setting-inject-context'),
        settingAppName: document.getElementById('setting-app-name'),
        skillsSearch: document.getElementById('skills-search'),
        skillsCatalog: document.getElementById('skills-catalog'),
        botNetworkStatus: document.getElementById('bot-network-status'),
        botConfigEditor: document.getElementById('rail-bot-config-editor') || document.getElementById('bot-config-editor'),
        chatChannelSelect: document.getElementById('chat-channel-select')
    };

    let botConfigData = null;

    // Active typewriter and elapsed timers
    let typewriterInterval = null;
    let isTypewriterActive = false;
    let skipTypewriterFunc = null;
    let activeStepTimer = null;
    let currentStepsData = {};
    let lastStateStep = 'idle';
    let liveAgentMessageElement = null;
    let activeBot = null;

    // marked.js configuration (loaded from CDN in index.html)
    if (window.marked) {
        marked.setOptions({
            breaks: true,
            gfm: true,
            langPrefix: 'hljs language-',
            highlight: function(code, lang) {
                if (!window.hljs) return code;
                if (lang && hljs.getLanguage(lang)) {
                    return hljs.highlight(code, { language: lang }).value;
                }
                return hljs.highlightAuto(code).value;
            }
        });
    }

    // ---------------------------------------------------------
    // Local Storage & History Helpers
    // ---------------------------------------------------------
    let saveTimer = null;

    function saveConversations() {
        if (saveTimer) clearTimeout(saveTimer);
        saveTimer = setTimeout(saveConversationsNow, 500);
    }

    function saveConversationsNow() {
        if (saveTimer) {
            clearTimeout(saveTimer);
            saveTimer = null;
        }
        try {
            localStorage.setItem('research_conversations', JSON.stringify(conversations));
            localStorage.setItem('active_conversation_id', activeConversationId);
        } catch (e) {
            console.error('Failed to persist conversations (storage full?)', e);
            evictOldestConversations(5);
            try {
                localStorage.setItem('research_conversations', JSON.stringify(conversations));
            } catch (e2) { /* storage still full — give up silently */ }
        }
    }

    window.addEventListener('beforeunload', saveConversationsNow);
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden') saveConversationsNow();
    });

    function evictOldestConversations(count) {
        const sorted = Object.values(conversations).sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp));
        let removed = 0;
        for (const convo of sorted) {
            if (removed >= count) break;
            if (convo.id === activeConversationId) continue;
            delete conversations[convo.id];
            removed++;
        }
    }

    function createNewConversation(prompt) {
        const total = Object.keys(conversations).length;
        if (total >= MAX_CONVERSATIONS) {
            evictOldestConversations(total - MAX_CONVERSATIONS + 1);
        }

        const id = 'conv_' + Date.now();
        conversations[id] = {
            id: id,
            prompt: prompt,
            messages: [
                { sender: 'user', text: prompt, timestamp: new Date().toISOString() }
            ],
            logs: [],
            steps: {},
            timestamp: new Date().toISOString(),
            channel: elements.chatChannelSelect ? elements.chatChannelSelect.value : 'common'
        };
        activeConversationId = id;
        saveConversationsNow();
        renderHistoryList();
        return id;
    }

    function exportConversation(convo) {
        const lines = [`# ${convo.prompt || 'Conversation'}`, '', `_Exported ${new Date().toLocaleString()}_`, ''];
        (convo.messages || []).forEach(msg => {
            const role = msg.sender === 'user' ? '## 🧑 User' : (msg.sender === 'agent' ? '## 🤖 Assistant' : '## ⚙️ System');
            lines.push(role, '', msg.text || '', '');
            if (msg.files && msg.files.length) {
                msg.files.forEach(f => lines.push(`- 📄 ${f.name} (${f.path})`));
                lines.push('');
            }
        });
        const blob = new Blob([lines.join('\n')], { type: 'text/markdown' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        const safeName = (convo.prompt || 'conversation').slice(0, 40).replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '_');
        a.download = (safeName || 'conversation') + '.md';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(a.href);
    }

    function updateStorageGauge() {
        const gauge = document.getElementById('storage-gauge-fill');
        if (!gauge) return;
        try {
            let total = 0;
            for (let x in localStorage) {
                if (localStorage.hasOwnProperty(x)) {
                    total += (localStorage[x].length + x.length) * 2;
                }
            }
            const limit = 5 * 1024 * 1024;
            const pct = Math.min(100, Math.max(0, (total / limit) * 100));
            gauge.style.width = `${pct}%`;
        } catch (e) {
            gauge.style.width = '0%';
        }
    }

    function renderHistoryList() {
        if (!elements.historyList) return;
        elements.historyList.innerHTML = '';
        const sortedConvos = Object.values(conversations).sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));

        const totalConvos = sortedConvos.length;
        updateStorageGauge();

        if (sortedConvos.length === 0) {
            elements.historyList.innerHTML = '<div class="empty-state" style="padding: 10px; font-style: italic; opacity: 0.7;">No history yet.</div>';
            return;
        }

        sortedConvos.forEach(convo => {
            const item = document.createElement('div');
            const isActive = convo.id === activeConversationId;
            item.className = `specimen-card ${isActive ? 'active' : ''}`;
            
            const idSuffix = convo.id.replace('conv_', '').slice(-6);
            const refId = `[REF_${idSuffix}]`;
            
            const monoId = document.createElement('div');
            monoId.className = 'specimen-mono-id';
            monoId.textContent = refId;
            item.appendChild(monoId);

            const titleDiv = document.createElement('div');
            titleDiv.className = 'specimen-title';
            titleDiv.textContent = convo.prompt;
            titleDiv.title = convo.prompt;
            titleDiv.addEventListener('click', () => {
                selectConversation(convo.id);
                setMobileView('workspace');
            });
            item.appendChild(titleDiv);
            
            const subheading = document.createElement('div');
            subheading.className = 'specimen-subheading';
            const dateStr = convo.timestamp ? new Date(convo.timestamp).toLocaleDateString() : 'N/A';
            subheading.textContent = `LOG_DATE: ${dateStr}`;
            item.appendChild(subheading);

            const actionsDiv = document.createElement('div');
            actionsDiv.className = 'history-item-actions';
            actionsDiv.style.marginTop = '8px';
            actionsDiv.style.display = 'flex';
            actionsDiv.style.gap = '8px';
            actionsDiv.style.justifyContent = 'flex-end';

            const exportBtn = document.createElement('button');
            exportBtn.className = 'zine-action-pill';
            exportBtn.style.padding = '2px 6px';
            exportBtn.style.fontSize = '9px';
            exportBtn.textContent = 'EXPORT';
            exportBtn.title = 'Export as Markdown';
            exportBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                exportConversation(convo);
            });

            const renameBtn = document.createElement('button');
            renameBtn.className = 'zine-action-pill';
            renameBtn.style.padding = '2px 6px';
            renameBtn.style.fontSize = '9px';
            renameBtn.textContent = 'RENAME';
            renameBtn.title = 'Rename session';
            renameBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                const newTitle = prompt('Enter new session name:', convo.prompt);
                if (newTitle && newTitle.trim()) {
                    convo.prompt = newTitle.trim();
                    saveConversationsNow();
                    renderHistoryList();
                }
            });

            const deleteBtn = document.createElement('button');
            deleteBtn.className = 'zine-action-pill';
            deleteBtn.style.padding = '2px 6px';
            deleteBtn.style.fontSize = '9px';
            deleteBtn.style.color = 'var(--accent-red)';
            deleteBtn.textContent = 'DELETE';
            deleteBtn.title = 'Delete session';
            deleteBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (confirm('Are you sure you want to delete this session?')) {
                    delete conversations[convo.id];
                    if (activeConversationId === convo.id) {
                        activeConversationId = null;
                    }
                    saveConversationsNow();
                    renderHistoryList();
                    loadActiveConversation();
                }
            });

            actionsDiv.appendChild(exportBtn);
            actionsDiv.appendChild(renameBtn);
            actionsDiv.appendChild(deleteBtn);
            item.appendChild(actionsDiv);

            elements.historyList.appendChild(item);
        });
    }

    function selectConversation(id) {
        activeConversationId = id;
        saveConversationsNow();
        renderHistoryList();
        loadActiveConversation();
    }

    function isLastAgentMessage(messages, currentIndex) {
        for (let i = currentIndex + 1; i < messages.length; i++) {
            if (messages[i].sender === 'agent') {
                return false;
            }
        }
        return true;
    }

    function loadActiveConversation() {
        if (!elements.messagesContainer) return;
        elements.messagesContainer.innerHTML = '';
        if (!activeConversationId || !conversations[activeConversationId]) {
            if (elements.chatChannelSelect) {
                elements.chatChannelSelect.value = 'common';
                if (elements.chatChannelSelect._zineSync) elements.chatChannelSelect._zineSync();
            }
            const welcomeName = settings.appDisplayName ? settings.appDisplayName.replace(/_/g, ' ') : "Research Assistant";
            appendSystemMessage(`Welcome to the ${welcomeName}. Query the agent stack below. Generates reports, downloads files, and analyzes financial markets.`);
            updateDiagnosticsPanel();
            return;
        }

        const convo = conversations[activeConversationId];
        if (elements.chatChannelSelect) {
            elements.chatChannelSelect.value = convo.channel || 'common';
            if (elements.chatChannelSelect._zineSync) elements.chatChannelSelect._zineSync();
        }
        convo.messages.forEach((msg, index) => {
            if (msg.sender === 'user') {
                appendUserMessage(msg.text, false, msg.timestamp);
            } else if (msg.sender === 'agent') {
                const steps = msg.steps || (index === convo.messages.length - 1 ? convo.steps : null);
                const logs = msg.logs || (index === convo.messages.length - 1 ? convo.logs : null);
                const stepStatus = msg.stepStatus || (index === convo.messages.length - 1 ? convo.step : null);
                const isRunning = lastStateStep === 'starting' || lastStateStep === 'running';
                const isLatest = isLastAgentMessage(convo.messages, index) && !isRunning;
                appendAgentMessage(msg.text, false, false, steps, logs, stepStatus, msg.files, msg.timestamp, msg.bot, isLatest);
            } else {
                appendSystemMessage(msg.text);
            }
        });

        currentStepsData = convo.steps || {};
        const isRunning = lastStateStep === 'starting' || lastStateStep === 'running';
        if (isRunning) {
            ensureAgentPlaceholder(activeBot);
            updateThinkingBlock(currentStepsData, convo.logs || [], lastStateStep, activeBot);
        }
        updateDiagnosticsPanel();
    }

    function escapeHtml(text) {
        return text
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function formatMarkdown(text) {
        if (!text) return '';

        // Web providers (Gemini, etc.) often return raw image URLs as plain
        // text. marked.js only renders explicit ![alt](url) image syntax, so
        // pre-process raw image links + Google gstatic thumbnails into markdown
        // image tags before compiling, skipping URLs already inside a markdown
        // image or a parenthesised link target.
        let processedText = text;
        try {
            const imagePattern = /(?<!\!\[[^\]]*\]\()(?<!\()(https?:\/\/[^\s)]+?\.(?:png|jpg|jpeg|gif|webp)(?:\?[^\s)]+)?|https?:\/\/encrypted-tbn[a-z0-9]\.gstatic\.com\/images\?q=tbn:[^\s)]+)/gi;
            processedText = processedText.replace(imagePattern, (match) => {
                return `\n\n![Web Image](${match})\n\n`;
            });
        } catch (e) {
            // Lookbehind is unsupported on very old engines — fall back to raw text.
            console.error("Image auto-embed error:", e);
            processedText = text;
        }

        if (window.marked) {
            return marked.parse(processedText);
        }
        return escapeHtml(processedText).replace(/\n/g, '<br>');
    }

    function enhanceCodeBlocks(container) {
        if (!container) return;
        container.querySelectorAll('pre').forEach(pre => {
            if (pre.parentElement && pre.parentElement.classList.contains('code-block-wrapper')) return;
            const wrapper = document.createElement('div');
            wrapper.className = 'code-block-wrapper';
            pre.parentNode.insertBefore(wrapper, pre);
            wrapper.appendChild(pre);
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'copy-code-btn';
            btn.textContent = 'Copy';
            btn.setAttribute('onclick', 'copyTextToClipboard(this)');
            wrapper.appendChild(btn);
        });
    }

    window.copyTextToClipboard = function(btn) {
        const wrapper = btn.closest('.code-block-wrapper');
        const codeElement = wrapper.querySelector('code') || wrapper.querySelector('pre');
        const textToCopy = codeElement.textContent;

        navigator.clipboard.writeText(textToCopy).then(() => {
            const oldText = btn.textContent;
            btn.textContent = 'Copied!';
            btn.style.color = 'var(--accent-green)';
            setTimeout(() => {
                btn.textContent = oldText;
                btn.style.color = '';
            }, 2000);
        }).catch(err => {
            console.error('Failed to copy text: ', err);
        });
    };

    function appendUserMessage(text, save = true, timestamp = null) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message user-message';
        const timeStr = timestamp ? new Date(timestamp).toLocaleTimeString() : new Date().toLocaleTimeString();
        const bodyHtml = escapeHtml(text).replace(/\n/g, '<br>');
        const collapsibleHtml = wrapCollapsibleContent(bodyHtml, text, true);
        msgDiv.innerHTML = `
            <div class="message-content message-bubble-user">
                <div class="message-timestamp">
                    ${timeStr}
                </div>
                <button class="message-copy-btn" title="Copy prompt" aria-label="Copy prompt">
                    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path>
                        <rect x="8" y="2" width="8" height="4" rx="1" ry="1"></rect>
                    </svg>
                </button>
                ${collapsibleHtml}
            </div>
        `;
        const bubble = msgDiv.querySelector('.message-bubble-user');
        if (bubble) bubble.dataset.rawText = text;
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);

        if (save && activeConversationId && conversations[activeConversationId]) {
            conversations[activeConversationId].messages.push({ sender: 'user', text: text, timestamp: new Date().toISOString() });
            saveConversationsNow();
        }
    }

    function appendSystemMessage(text) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message system-message';
        msgDiv.innerHTML = `
            <div class="message-content">
                <p>${escapeHtml(text)}</p>
            </div>
        `;
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);
    }

    function renderApprovalCard(data) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message approval-card-message';
        
        const labelMap = {
            once: "Just this once",
            session: "This session",
            always: "Always allow",
            deny: "Deny"
        };
        
        let scopeNoteHtml = '';
        if (data.choices && data.choices.includes('always') && data.scope_note) {
            scopeNoteHtml = `
                <div class="approval-scope-warning">
                    <strong>⚠️ SAFETY WARNING:</strong> ${escapeHtml(data.scope_note)}
                </div>
            `;
        }
        
        const targetHtml = data.target ? `<div style="font-size: 11px; opacity: 0.8; margin-top: 4px;">Target: <code>${escapeHtml(data.target)}</code></div>` : '';
        
        msgDiv.innerHTML = `
            <div class="approval-card-content">
                <div class="section-tag" style="margin-bottom: 8px; background-color: var(--ink-black); color: var(--canvas-bg);">[APPROVAL_REQUIRED]</div>
                <div class="approval-card-action-box">
                    Action: <code>${escapeHtml(data.action)}</code>
                    ${targetHtml}
                </div>
                <div style="margin-bottom: 8px; font-size: 12.5px; line-height: 1.5;">
                    <strong>Reason:</strong> ${escapeHtml(data.reason)}
                </div>
                <div style="margin-bottom: 12px; font-size: 12.5px; line-height: 1.5;">
                    <strong>Consequence of denial:</strong> ${escapeHtml(data.consequence)}
                </div>
                ${scopeNoteHtml}
                <div class="approval-choices-container">
                    <!-- Choices buttons will be appended here -->
                </div>
                <div class="approval-status-message" style="display: none;"></div>
            </div>
        `;
        
        const choicesContainer = msgDiv.querySelector('.approval-choices-container');
        const statusMessage = msgDiv.querySelector('.approval-status-message');
        
        if (data.choices && data.choices.length) {
            data.choices.forEach(choice => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = `zine-action-pill approval-btn-${choice}`;
                btn.textContent = labelMap[choice] || choice;
                
                btn.addEventListener('click', () => {
                    const allBtns = choicesContainer.querySelectorAll('button');
                    allBtns.forEach(b => {
                        b.disabled = true;
                        b.style.opacity = '0.5';
                        b.style.cursor = 'not-allowed';
                    });
                    
                    statusMessage.style.display = 'block';
                    statusMessage.textContent = 'Sending decision…';
                    
                    fetch('/api/gateway/approval', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ session_key: data.session_key, decision: choice })
                    })
                    .then(response => {
                        if (!response.ok) {
                            throw new Error(`HTTP error ${response.status}`);
                        }
                        return response.json();
                    })
                    .then(res => {
                        const decisionLabel = labelMap[choice] || choice;
                        if (choice === 'deny') {
                            statusMessage.innerHTML = `<span style="color: var(--dusty-rose);">✗ Denied (${decisionLabel})</span>`;
                        } else {
                            statusMessage.innerHTML = `<span style="color: var(--olive-green);">✓ Approved (${decisionLabel})</span>`;
                        }
                        choicesContainer.style.display = 'none';
                    })
                    .catch(err => {
                        console.error('Failed to submit approval decision:', err);
                        allBtns.forEach(b => {
                            b.disabled = false;
                            b.style.opacity = '1';
                            b.style.cursor = 'pointer';
                        });
                        statusMessage.innerHTML = `<span style="color: var(--dusty-rose);">Error: Failed to send decision. Try again.</span>`;
                    });
                });
                
                choicesContainer.appendChild(btn);
            });
        }
        
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);
    }

    function appendFileCards(container, files) {
        if (!container || !files || !files.length) return;
        const wrap = document.createElement('div');
        wrap.className = 'file-cards';
        files.forEach(file => {
            const card = document.createElement('div');
            card.className = 'file-card';
            const nameSpan = document.createElement('span');
            nameSpan.className = 'file-card-name';
            nameSpan.textContent = `📄 ${file.name}`;
            nameSpan.title = file.path;
            
            const actionsDiv = document.createElement('div');
            actionsDiv.style.display = 'flex';
            actionsDiv.style.gap = '8px';
            actionsDiv.style.alignItems = 'center';

            const previewBtn = document.createElement('button');
            previewBtn.className = 'file-card-preview';
            previewBtn.textContent = 'Preview';
            previewBtn.addEventListener('click', (e) => {
                e.preventDefault();
                previewFile(file.path, file.name);
            });

            const dlBtn = document.createElement('a');
            dlBtn.className = 'file-card-download';
            dlBtn.textContent = 'Download';
            dlBtn.href = `/api/download?path=${encodeURIComponent(file.path)}`;
            dlBtn.setAttribute('download', file.name);
            
            actionsDiv.appendChild(previewBtn);
            actionsDiv.appendChild(dlBtn);

            card.appendChild(nameSpan);
            card.appendChild(actionsDiv);
            wrap.appendChild(card);
        });
        container.appendChild(wrap);
        scrollToBottom(elements.messagesContainer);
    }

    function getThinkingStatusText(steps, status) {
        if (status === 'starting') return 'Starting research agent...';
        if (status === 'complete') return 'Thinking process completed';
        if (status === 'error') return 'Thinking process failed';
        if (status === 'cancelled') return 'Thinking process cancelled';

        const activeStepEntry = Object.entries(steps).find(([_, data]) => data.status === 'active');
        if (activeStepEntry) {
            const [stepName, stepData] = activeStepEntry;
            const emoji = stepData.emoji || '⚙️';
            const msg = stepData.message || 'thinking...';
            return `${emoji} ${stepName}: ${msg}`;
        }
        return 'Thinking...';
    }

    function renderThinkingHtml(steps, logs, status, isOpen = false) {
        const statusIcon = status === 'complete' ? '✅' : (status === 'error' || status === 'cancelled' ? '❌' : '⏳');
        const statusText = getThinkingStatusText(steps, status);

        // No more "🤖 LOCAL_AGENT 11.2s" step-card bloat. The substance is the
        // reasoning + actions in the logs body below. We keep ONE small live
        // timer line (it ticks while running, freezes at the final total) —
        // driven by the .thinking-live-timer element (see live-tick logic).
        let stepsHtml = '';
        const running = status !== 'complete' && status !== 'error' && status !== 'cancelled';
        // Final elapsed = max step duration if present (set when run completes).
        let finalSecs = 0;
        Object.values(steps || {}).forEach(s => { if (s.duration) finalSecs = Math.max(finalSecs, s.duration); });

        let logsHtml = '';
        if (logs && logs.length > 0) {
            const prefixLines = logs.map(line => {
                return `<div class="console-entry"><span class="console-prompt">&gt;</span><span>${escapeHtml(line)}</span></div>`;
            }).join('');
            logsHtml = `<div class="thinking-logs-console">${prefixLines}</div>`;
        } else {
            logsHtml = `<div class="thinking-logs-console"><div class="console-entry"><span class="console-prompt">&gt;</span><span>Console idle...</span></div></div>`;
        }

        // Collapsed → a single small "Expand" affordance (clickable to open).
        // Expanded → ONLY the reasoning + actions taken (no THINKING_LOGS title,
        // no status pill, no chrome). The substance, nothing else.
        const timerHtml = `
            <div class="thinking-timer-row" style="font-family:var(--font-mono); font-size:10px; opacity:0.7; margin-bottom:8px;">
                <span class="thinking-live-timer" data-running="${running ? '1' : '0'}" data-final="${finalSecs.toFixed(1)}">${running ? '0.0' : finalSecs.toFixed(1)}s</span>
                ${running ? ' · thinking…' : ''}
            </div>`;
        return `
            <div class="thinking-analysis-panel">
                <div class="thinking-title-bar">
                    <span class="thinking-collapsed-label">${statusIcon} Expand</span>
                </div>
                <div class="thinking-details">
                    ${timerHtml}
                    ${stepsHtml}
                    ${logsHtml}
                </div>
            </div>
        `;
    }

    // Live-tick timer: every running thinking-timer counts up from when it
    // first appeared; freezes at its data-final the moment the run completes
    // (data-running flips to "0", re-rendered by renderThinkingHtml).
    const _timerStarts = new WeakMap();
    setInterval(() => {
        document.querySelectorAll('.thinking-live-timer').forEach(el => {
            if (el.getAttribute('data-running') === '1') {
                if (!_timerStarts.has(el)) _timerStarts.set(el, performance.now());
                const secs = (performance.now() - _timerStarts.get(el)) / 1000;
                el.textContent = secs.toFixed(1) + 's';
            } else {
                // Frozen — show the real final total.
                const f = parseFloat(el.getAttribute('data-final') || '0');
                if (f > 0) el.textContent = f.toFixed(1) + 's';
            }
        });
    }, 100);

    // Finalize a message's thinking panel when the run completes: freeze its
    // live timer at the elapsed total, collapse the panel back to its "Expand"
    // chip, and drop any lingering typing indicator. Fixes the "panel left
    // running with dots and no answer" dangling state.
    // Sweep the message container and kill ANY orphan loading state — bouncing
    // typing dots (.agent-typing-indicator) and a still-running live timer — that
    // a per-element finalize missed. Called on cancel/error so the bubble can never
    // be left "bubbling" no matter which code path created the loader.
    function clearOrphanLoaders() {
        const container = elements.messagesContainer;
        if (!container) return;
        container.querySelectorAll('.agent-typing-indicator').forEach(el => el.remove());
        container.querySelectorAll('[data-streaming="1"]').forEach(el => {
            delete el.dataset.streaming;
        });
        container.querySelectorAll('.thinking-live-timer[data-running="1"]').forEach(t => {
            const shown = (t.textContent || '').trim();
            t.setAttribute('data-running', '0');
            if (shown && shown !== '0.0s') t.setAttribute('data-final', shown.replace('s', ''));
        });
    }

    function finalizeThinkingPanel(msgDiv) {
        if (!msgDiv) return;
        const timer = msgDiv.querySelector('.thinking-live-timer');
        if (timer && timer.getAttribute('data-running') === '1') {
            // Freeze at whatever it currently reads (the live elapsed).
            const shown = (timer.textContent || '').trim();
            timer.setAttribute('data-running', '0');
            if (shown && shown !== '0.0s') timer.setAttribute('data-final', shown.replace('s', ''));
        }
        const wrap = msgDiv.querySelector('.thinking-container-wrapper');
        if (wrap) {
            wrap.classList.remove('analysis-open');     // collapse to "Expand"
            wrap.dataset.userToggled = '1';             // stop auto-open re-expanding it
        }
        const typing = msgDiv.querySelector('.agent-typing-indicator');
        if (typing) typing.remove();
        msgDiv.classList.remove('active-thinking');
    }

    function ensureAgentPlaceholder(bot = null) {
        const botNames = {
            'gateway': 'IM_MINKOOK // GATEWAY',
            'openclaw': 'FASHION // OPENCLAW',
            'bridge': 'ROKETPUNCHABLUU // BRIDGE'
        };
        const headerText = botNames[(bot || '').toLowerCase()] || 'RESEARCH_EXCERPT // LIVE_STREAM';
        
        if (liveAgentMessageElement && document.body.contains(liveAgentMessageElement)) {
            const timeEl = liveAgentMessageElement.querySelector('.message-timestamp');
            if (timeEl) {
                timeEl.textContent = new Date().toLocaleTimeString();
            }
            // Fix stale bot identity: the placeholder may have been created with
            // the PREVIOUS bot's name/avatar (activeBot was stale when the turn
            // started). Once the real bot is known, swap the author row so the
            // typing indicator + bubble show the correct identity immediately,
            // without waiting for a page reload / history re-render.
            if (bot) {
                const currentNameEl = liveAgentMessageElement.querySelector('.message-author-name');
                const currentBot = currentNameEl ? (currentNameEl.dataset.bot || '').toLowerCase() : '';
                const targetBot = bot.toLowerCase();
                if (currentBot !== targetBot) {
                    const oldRow = liveAgentMessageElement.querySelector('.message-author-row');
                    const newRow = buildAuthorRow(bot);
                    if (oldRow) {
                        liveAgentMessageElement.replaceChild(newRow, oldRow);
                    } else {
                        liveAgentMessageElement.insertBefore(newRow, liveAgentMessageElement.firstChild);
                    }
                }
            }
            return liveAgentMessageElement;
        }

        // A genuinely new agent turn/hop is starting — collapse every prior
        // thinking block so only the freshest one stays open (the accordion).
        // In the common room this also collapses earlier bots' logs as the
        // collaborative turn hops from gateway → bridge → … .
        collapseAllThinking();

        const msgDiv = document.createElement('div');
        msgDiv.className = 'message agent-message active-thinking';

        // Messaging-app author header (avatar + name) above the bubble.
        if (bot) msgDiv.appendChild(buildAuthorRow(bot));

        const contentDiv = document.createElement('div');
        contentDiv.className = 'message-content message-bubble-agent';

        const timeEl = document.createElement('div');
        timeEl.className = 'message-timestamp';
        timeEl.textContent = new Date().toLocaleTimeString();
        contentDiv.appendChild(timeEl);

        const copyBtn = document.createElement('button');
        copyBtn.className = 'message-copy-btn';
        copyBtn.title = 'Copy response';
        copyBtn.setAttribute('aria-label', 'Copy response');
        copyBtn.innerHTML = `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path><rect x="8" y="2" width="8" height="4" rx="1" ry="1"></rect></svg>`;
        contentDiv.appendChild(copyBtn);

        const thinkingDiv = document.createElement('div');
        thinkingDiv.className = 'thinking-container-wrapper';
        contentDiv.appendChild(thinkingDiv);

        // Subtle "typing" indicator while the answer streams in (replaces the
        // old always-visible THINKING_LOGS console).
        const typing = document.createElement('div');
        typing.className = 'agent-typing-indicator';
        typing.innerHTML = '<span></span><span></span><span></span>';
        contentDiv.appendChild(typing);

        const answerDiv = document.createElement('div');
        answerDiv.className = 'answer-container botanical-body-serif';
        contentDiv.appendChild(answerDiv);

        msgDiv.appendChild(contentDiv);
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);

        liveAgentMessageElement = msgDiv;
        return liveAgentMessageElement;
    }

    // Builds the <avatar + name> row shown above an agent bubble.
    // The gateway bot IS Hermes — it gets the special name-card + rosy overlay
    // treatment (header band on replies). Other bots render plain.
    function isHermesBot(bot) {
        return (bot || '').toLowerCase() === 'gateway';
    }

    function buildAuthorRow(bot) {
        const ident = getBotIdentity(bot);
        const row = document.createElement('div');
        row.className = 'message-author-row';
        if (isHermesBot(bot)) {
            row.classList.add('hermes-namecard');
            // The rosy overlay lives in the header band, blooming rightward from
            // the name-card. Opacity is driven by the --hermes-overlay-opacity
            // CSS var (settings slider). The image is swappable via the
            // --hermes-overlay-img var (defaults to the bundled asset).
            const overlay = document.createElement('div');
            overlay.className = 'hermes-namecard-overlay';
            overlay.setAttribute('aria-hidden', 'true');
            row.appendChild(overlay);
        }
        const avatar = document.createElement('div');
        renderAvatarInto(avatar, (bot || '').toLowerCase());
        const name = document.createElement('span');
        name.className = 'message-author-name';
        name.dataset.bot = (bot || '').toLowerCase();
        name.textContent = ident.name;
        row.appendChild(avatar);
        row.appendChild(name);
        return row;
    }

    function updateThinkingBlock(steps, logs, status, bot = null) {
        const isDone = status === 'complete' || status === 'error' || status === 'cancelled';
        // Don't spawn a NEW empty placeholder for a state update that arrives
        // after the answer already finalized (the "dangling empty card" bug).
        if (isDone && !liveAgentMessageElement) { updateDiagnosticsPanel(); return; }
        const msgDiv = ensureAgentPlaceholder(bot);
        const thinkingDiv = msgDiv.querySelector('.thinking-container-wrapper');
        if (!thinkingDiv) { updateDiagnosticsPanel(); return; }

        const running = status !== 'complete' && status !== 'error' && status !== 'cancelled';
        const panelExists = !!thinkingDiv.querySelector('.thinking-analysis-panel');

        if (!panelExists) {
            // First render only — build the panel once.
            thinkingDiv.innerHTML = renderThinkingHtml(steps, logs, status);
        } else {
            // Panel already exists — UPDATE IN PLACE (no full re-render). This is
            // the fix for the epileptic flash: rebuilding innerHTML on every
            // streamed token strobed the blue card and reset the live timer.
            // Only the log body (reasoning text) changes per token.
            const console_ = thinkingDiv.querySelector('.thinking-logs-console');
            if (console_) {
                const lines = (logs || []).map(line =>
                    `<div class="console-entry"><span class="console-prompt">&gt;</span><span>${escapeHtml(line)}</span></div>`
                ).join('') || '<div class="console-entry"><span class="console-prompt">&gt;</span><span>…</span></div>';
                console_.innerHTML = lines;
            }
            // Reflect completion: flip the timer to frozen so it stops ticking.
            if (!running) {
                const timer = thinkingDiv.querySelector('.thinking-live-timer');
                if (timer) timer.setAttribute('data-running', '0');
            }
        }

        // Auto-expand while deep+running; collapse when done (unless user toggled).
        const stepCount = steps ? Object.keys(steps).length : 0;
        const deep = stepCount >= 2 || (logs && logs.length > 0);
        if (!thinkingDiv.dataset.userToggled) {
            if (deep && running) thinkingDiv.classList.add('analysis-open');
            else if (!running) thinkingDiv.classList.remove('analysis-open');
        }
        updateDiagnosticsPanel();
        scrollToBottom(elements.messagesContainer);
    }

    function typewriteIntoElement(msgDiv, answerDiv, text, onDone) {
        if (isTypewriterActive && skipTypewriterFunc) skipTypewriterFunc();

        const formattedHtml = formatMarkdown(text);
        isTypewriterActive = true;
        let currentLength = 0;
        const speed = 25;
        const stepSize = 3;

        const finish = () => {
            clearInterval(typewriterInterval);
            answerDiv.innerHTML = formattedHtml;
            enhanceCodeBlocks(answerDiv);
            isTypewriterActive = false;
            skipTypewriterFunc = null;
            msgDiv.removeEventListener('click', skipHandler);
            msgDiv.style.cursor = '';
            msgDiv.title = '';
            scrollToBottom(elements.messagesContainer);
            if (onDone) onDone();
        };
        const skipHandler = () => finish();
        skipTypewriterFunc = skipHandler;
        msgDiv.addEventListener('click', skipHandler);
        msgDiv.style.cursor = 'pointer';
        msgDiv.title = 'Click to skip typewriter effect';

        typewriterInterval = setInterval(() => {
            currentLength += stepSize;
            if (currentLength >= text.length) {
                finish();
            } else {
                answerDiv.innerHTML = formatMarkdown(text.slice(0, currentLength)) + '<span class="typewriter-cursor">|</span>';
                scrollToBottom(elements.messagesContainer);
            }
        }, speed);
    }

    // Stream the answer token-by-token into the live bubble as deltas arrive.
    // Accumulates raw text on the element and re-renders markdown each delta,
    // with a trailing cursor. The final 'answer' message reconciles the text.
    function appendAnswerDelta(delta, bot = null) {
        if (!delta) return;
        const msgDiv = ensureAgentPlaceholder(bot);
        const answerDiv = msgDiv.querySelector('.answer-container');
        if (!answerDiv) return;
        const contentDiv = msgDiv.querySelector('.message-bubble-agent');
        // Mark this card as owned by the live stream so the final 'answer' and
        // any late 'state' reconcile into THIS card (never spawn a duplicate).
        msgDiv.dataset.streaming = '1';
        liveAgentMessageElement = msgDiv;
        if (isTypewriterActive && skipTypewriterFunc) skipTypewriterFunc();
        msgDiv.classList.remove('active-thinking');
        const typingEl = msgDiv.querySelector('.agent-typing-indicator');
        if (typingEl) typingEl.remove();
        const prev = answerDiv.dataset.streamRaw || '';
        const next = prev + delta;
        answerDiv.dataset.streamRaw = next;
        if (contentDiv) contentDiv.dataset.rawText = next;
        answerDiv.innerHTML = formatMarkdown(next) + '<span class="typewriter-cursor">|</span>';
        scrollToBottom(elements.messagesContainer);
    }

    function typewriteAnswerInPlaceholder(text, save = true, files = null, bot = null) {
        // If a stream is in progress, ALWAYS reconcile into that exact card —
        // never let ensureAgentPlaceholder spawn a duplicate (the double-card bug).
        let msgDiv;
        if (liveAgentMessageElement && liveAgentMessageElement.dataset.streaming === '1'
            && document.body.contains(liveAgentMessageElement)) {
            msgDiv = liveAgentMessageElement;
        } else {
            msgDiv = ensureAgentPlaceholder(bot);
        }
        const answerDiv = msgDiv.querySelector('.answer-container');
        if (!answerDiv) return;
        const contentDiv = msgDiv.querySelector('.message-bubble-agent');
        if (contentDiv) contentDiv.dataset.rawText = text;
        // Idempotent: if this card was already finalized, do nothing (a late
        // duplicate 'answer'/'state' must not re-render or re-typewrite).
        if (msgDiv.dataset.finalized === '1') return;

        // If we streamed this answer via deltas, finalize in place — no re-typewriting.
        if (answerDiv.dataset.streamRaw || msgDiv.dataset.streaming === '1') {
            answerDiv.innerHTML = formatMarkdown(text || answerDiv.dataset.streamRaw || '');
            enhanceCodeBlocks(answerDiv);
            delete answerDiv.dataset.streamRaw;
            delete msgDiv.dataset.streaming;
            msgDiv.dataset.finalized = '1';
            msgDiv.classList.remove('active-thinking');
            const t = msgDiv.querySelector('.agent-typing-indicator'); if (t) t.remove();
            if (bot && !msgDiv.querySelector('.message-author-row')) msgDiv.insertBefore(buildAuthorRow(bot), msgDiv.firstChild);
            if (files && files.length) appendFileCards(msgDiv.querySelector('.message-content'), files);
            finalizeThinkingPanel(msgDiv);   // freeze timer + collapse the panel
            if (save && activeConversationId && conversations[activeConversationId]) {
                conversations[activeConversationId].messages = conversations[activeConversationId].messages || [];
                conversations[activeConversationId].messages.push({
                    sender: 'agent', text: text, timestamp: new Date().toISOString(), bot: bot
                });
                saveConversations();
            }
            liveAgentMessageElement = null;
            return;
        }

        msgDiv.classList.remove('active-thinking');
        const typingEl = msgDiv.querySelector('.agent-typing-indicator');
        if (typingEl) typingEl.remove();
        // The answer always knows its bot — ensure the author header exists even
        // if the placeholder was created before the bot was known.
        if (bot && !msgDiv.querySelector('.message-author-row')) {
            msgDiv.insertBefore(buildAuthorRow(bot), msgDiv.firstChild);
        }
        if (files && files.length) {
            appendFileCards(msgDiv.querySelector('.message-content'), files);
        }

        typewriteIntoElement(msgDiv, answerDiv, text, () => {
            const rawText = text;
            const renderedHtml = answerDiv.innerHTML;
            answerDiv.innerHTML = wrapCollapsibleContent(renderedHtml, rawText, false);
            finalizeThinkingPanel(msgDiv);   // freeze timer + collapse panel
            liveAgentMessageElement = null;
            updateDiagnosticsPanel();
        });

        if (save && activeConversationId && conversations[activeConversationId]) {
            const message = { 
                sender: 'agent', 
                text: text, 
                timestamp: new Date().toISOString(), 
                bot: bot,
                steps: currentStepsData ? { ...currentStepsData } : null,
                logs: currentLogsData ? [ ...currentLogsData ] : null,
                stepStatus: 'complete'
            };
            if (files && files.length) message.files = files;
            conversations[activeConversationId].messages.push(message);
            conversations[activeConversationId].step = 'complete';
            if (currentStepsData) {
                conversations[activeConversationId].steps = currentStepsData;
            }
            saveConversationsNow();
        }
    }

    function appendAgentMessage(text, useTypewriter = true, save = true, steps = null, logs = null, stepStatus = null, files = null, timestamp = null, bot = null, isLatest = false) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message agent-message';

        if (bot) msgDiv.appendChild(buildAuthorRow(bot));

        const contentDiv = document.createElement('div');
        contentDiv.className = 'message-content message-bubble-agent';
        contentDiv.dataset.rawText = text;

        const timeEl = document.createElement('div');
        timeEl.className = 'message-timestamp';
        timeEl.textContent = timestamp ? new Date(timestamp).toLocaleTimeString() : new Date().toLocaleTimeString();
        contentDiv.appendChild(timeEl);

        const copyBtn = document.createElement('button');
        copyBtn.className = 'message-copy-btn';
        copyBtn.title = 'Copy response';
        copyBtn.setAttribute('aria-label', 'Copy response');
        copyBtn.innerHTML = `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path><rect x="8" y="2" width="8" height="4" rx="1" ry="1"></rect></svg>`;
        contentDiv.appendChild(copyBtn);

        if ((steps && Object.keys(steps).length > 0) || (logs && logs.length > 0) || stepStatus) {
            const thinkingHtml = renderThinkingHtml(steps || {}, logs || [], stepStatus || 'complete', isLatest);
            const thinkingWrapper = document.createElement('div');
            thinkingWrapper.className = 'thinking-container-wrapper';
            thinkingWrapper.innerHTML = thinkingHtml;
            contentDiv.appendChild(thinkingWrapper);
        }

        const answerDiv = document.createElement('div');
        answerDiv.className = 'answer-container botanical-body-serif';
        contentDiv.appendChild(answerDiv);

        msgDiv.appendChild(contentDiv);
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);

        if (files && files.length) {
            appendFileCards(contentDiv, files);
        }

        if (useTypewriter) {
            typewriteIntoElement(msgDiv, answerDiv, text, () => {
                const rawText = text;
                const renderedHtml = answerDiv.innerHTML;
                answerDiv.innerHTML = wrapCollapsibleContent(renderedHtml, rawText, false);
            });
        } else {
            const renderedHtml = formatMarkdown(text);
            answerDiv.innerHTML = wrapCollapsibleContent(renderedHtml, text, false);
            enhanceCodeBlocks(answerDiv);
        }

        scrollToBottom(elements.messagesContainer);

        if (save && activeConversationId && conversations[activeConversationId]) {
            const message = { 
                sender: 'agent', 
                text: text, 
                timestamp: new Date().toISOString(), 
                bot: bot,
                steps: steps ? { ...steps } : (currentStepsData ? { ...currentStepsData } : null),
                logs: logs ? [ ...logs ] : (currentLogsData ? [ ...currentLogsData ] : null),
                stepStatus: stepStatus || 'complete'
            };
            if (files && files.length) message.files = files;
            conversations[activeConversationId].messages.push(message);
            conversations[activeConversationId].step = 'complete';
            if (currentStepsData) {
                conversations[activeConversationId].steps = currentStepsData;
            }
            saveConversationsNow();
        }
    }

    function scrollToBottom(container) {
        if (!container) return;
        container.scrollTop = container.scrollHeight;
    }

    function startStepTimer() {
        if (activeStepTimer) return;
        activeStepTimer = setInterval(() => {
            Object.entries(currentStepsData).forEach(([stepName, stepData]) => {
                if (stepData.status === 'active') {
                    stepData.duration = (stepData.duration || 0) + 0.1;
                    const inlineTimeSpan = document.querySelector(`#inline-step-${stepName} .thinking-step-time`);
                    if (inlineTimeSpan) {
                        inlineTimeSpan.textContent = `${stepData.duration.toFixed(1)}s`;
                    }
                }
            });
        }, 100);
    }

    function stopStepTimer() {
        if (activeStepTimer) {
            clearInterval(activeStepTimer);
            activeStepTimer = null;
        }
    }

    function addPendingFiles(fileList) {
        Array.from(fileList || []).forEach(file => {
            if (!pendingFiles.some(f => f.name === file.name && f.size === file.size)) {
                pendingFiles.push(file);
            }
        });
        renderFileBadges();
    }

    function clearPendingFiles() {
        pendingFiles = [];
        renderFileBadges();
    }

    function renderFileBadges() {
        const container = elements.fileBadges;
        if (!container) return;
        container.innerHTML = '';
        if (pendingFiles.length === 0) {
            container.classList.add('hidden');
            return;
        }
        container.classList.remove('hidden');
        pendingFiles.forEach((file, index) => {
            const badge = document.createElement('span');
            badge.className = 'file-badge';
            const name = document.createElement('span');
            name.textContent = `📎 ${file.name}`;
            badge.appendChild(name);
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'file-badge-remove';
            removeBtn.textContent = '✕';
            removeBtn.addEventListener('click', () => {
                pendingFiles.splice(index, 1);
                renderFileBadges();
            });
            badge.appendChild(removeBtn);
            container.appendChild(badge);
        });
    }

    async function uploadPendingFiles() {
        isUploading = true;
        try {
            const formData = new FormData();
            pendingFiles.forEach(file => formData.append('files', file, file.name));
            const res = await fetch('/api/upload', { method: 'POST', body: formData });
            if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
            if (!res.ok) throw new Error(`Upload failed (${res.status})`);
            const data = await res.json();
            clearPendingFiles();
            return (data.files || []).map(f => f.path);
        } finally {
            isUploading = false;
        }
    }

    function loadDirectory(path) {
        currentPath = path;
        fetch(`/api/files?path=${encodeURIComponent(path)}`)
            .then(res => {
                if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                if (!res.ok) throw new Error('Failed to load directory');
                return res.json();
            })
            .then(files => {
                renderBreadcrumbs(path);
                renderFileList(files);
            })
            .catch(err => {
                console.error(err);
                elements.fileList.innerHTML = `<li class="empty-state" style="color:var(--accent-red)">Failed to load: ${escapeHtml(err.message)}</li>`;
            });
    }

    function renderBreadcrumbs(path) {
        if (!elements.breadcrumbs) return;
        elements.breadcrumbs.innerHTML = '';
        const rootSpan = document.createElement('span');
        rootSpan.className = 'breadcrumb-item';
        rootSpan.textContent = 'This PC';
        rootSpan.addEventListener('click', () => loadDirectory(''));
        elements.breadcrumbs.appendChild(rootSpan);

        if (!path) return;
        let cleanPath = path.replace(/\\/g, '/');
        if (cleanPath.endsWith('/') && !cleanPath.endsWith(':/')) cleanPath = cleanPath.slice(0, -1);

        const parts = cleanPath.split('/').filter(p => p !== '');
        let accumulatedPath = '';
        parts.forEach((part, index) => {
            if (part.endsWith(':')) accumulatedPath = part + '/';
            else accumulatedPath += (accumulatedPath && !accumulatedPath.endsWith('/') ? '/' : '') + part;

            const breadcrumbSpan = document.createElement('span');
            breadcrumbSpan.className = 'breadcrumb-item';
            breadcrumbSpan.textContent = part;
            const targetPath = accumulatedPath;
            breadcrumbSpan.addEventListener('click', () => loadDirectory(targetPath));
            elements.breadcrumbs.appendChild(breadcrumbSpan);
        });
    }

    function renderFileList(files) {
        if (!elements.fileList) return;
        elements.fileList.innerHTML = '';
        if (files.length === 0) {
            elements.fileList.innerHTML = '<li class="empty-state">No files in directory.</li>';
            return;
        }
        files.forEach(file => {
            const li = document.createElement('li');
            li.className = 'file-item';
            const fileIcon = file.isDir ? '📁' : '📄';
            let fileSizeStr = '';
            if (!file.isDir && file.size !== null) {
                if (file.size < 1024) fileSizeStr = `${file.size} B`;
                else if (file.size < 1048576) fileSizeStr = `${(file.size / 1024).toFixed(1)} KB`;
                else fileSizeStr = `${(file.size / 1048576).toFixed(1)} MB`;
            }
            li.innerHTML = `
                <div class="file-item-name" style="display:flex; align-items:center; gap:8px;">
                    <span>${fileIcon}</span>
                    <span class="file-name-text" style="white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:160px;">${escapeHtml(file.name)}</span>
                    ${fileSizeStr ? `<span style="font-size: 0.7rem; color: var(--text-secondary); white-space:nowrap;">(${fileSizeStr})</span>` : ''}
                </div>
                <div class="file-item-actions">
                    ${file.isDir ? '' : `<button class="file-action-btn preview-btn" style="background:none; border:none; color:var(--accent-blue); cursor:pointer; font-size:0.8rem; margin-right:8px;">Preview</button>`}
                    <button class="file-action-btn download-btn" style="background:none; border:none; color:var(--accent-blue); cursor:pointer; font-size:0.8rem;">${file.isDir ? 'Open' : 'Get'}</button>
                </div>
            `;
            if (file.isDir) {
                li.querySelector('.download-btn').addEventListener('click', (e) => { e.stopPropagation(); loadDirectory(file.path); });
                li.addEventListener('click', () => loadDirectory(file.path));
            } else {
                li.querySelector('.preview-btn').addEventListener('click', (e) => { e.stopPropagation(); previewFile(file.path, file.name); });
                li.querySelector('.download-btn').addEventListener('click', (e) => { e.stopPropagation(); triggerFileDownload(file.path); });
                li.addEventListener('click', () => previewFile(file.path, file.name));
            }

            // Copy absolute path: right-click (PC) or long-press (mobile).
            li.addEventListener('contextmenu', (e) => {
                e.preventDefault();
                copyPathToClipboard(file.path, file.name);
            });
            let longPressTimer = null;
            let longPressFired = false;
            const cancelLongPress = () => {
                if (longPressTimer) { clearTimeout(longPressTimer); longPressTimer = null; }
            };
            li.addEventListener('touchstart', () => {
                longPressFired = false;
                cancelLongPress();
                longPressTimer = setTimeout(() => {
                    longPressFired = true;
                    if (navigator.vibrate) { try { navigator.vibrate(30); } catch (e) {} }
                    copyPathToClipboard(file.path, file.name);
                }, 500);
            }, { passive: true });
            li.addEventListener('touchmove', cancelLongPress, { passive: true });
            li.addEventListener('touchend', (e) => {
                cancelLongPress();
                // Suppress the click-through (preview/open) that follows a long-press copy.
                if (longPressFired) { e.preventDefault(); longPressFired = false; }
            });

            elements.fileList.appendChild(li);
        });
    }

    // Copy a file's absolute machine path to the clipboard and flash a
    // monospace zine toast confirming the copy.
    function copyPathToClipboard(absPath, fileName) {
        const path = absPath || '';
        const done = () => showExplorerToast(`📋 COPIED PATH${fileName ? ` // ${fileName}` : ''}`, path);
        const fail = () => showExplorerToast('⚠ COPY FAILED', path, true);
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(path).then(done).catch(() => {
                if (legacyCopyText(path)) done(); else fail();
            });
        } else {
            if (legacyCopyText(path)) done(); else fail();
        }
    }

    // Fallback clipboard write for insecure contexts / older browsers.
    function legacyCopyText(text) {
        try {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.focus();
            ta.select();
            const ok = document.execCommand('copy');
            document.body.removeChild(ta);
            return ok;
        } catch (e) {
            return false;
        }
    }

    let explorerToastTimer = null;
    function showExplorerToast(title, detail, isError = false) {
        let toast = document.getElementById('explorer-toast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'explorer-toast';
            document.body.appendChild(toast);
        }
        toast.classList.toggle('explorer-toast-error', !!isError);
        toast.innerHTML = `
            <div class="explorer-toast-title">${escapeHtml(title)}</div>
            ${detail ? `<div class="explorer-toast-path">${escapeHtml(detail)}</div>` : ''}
        `;
        // Force reflow so the entrance transition replays on rapid repeats.
        void toast.offsetWidth;
        toast.classList.add('explorer-toast-visible');
        if (explorerToastTimer) clearTimeout(explorerToastTimer);
        explorerToastTimer = setTimeout(() => {
            toast.classList.remove('explorer-toast-visible');
        }, 2600);
    }

    // Click the empty area of the breadcrumbs bar → turn it into a path input.
    // Paste an absolute path + Enter to navigate there; Escape/blur restores
    // the breadcrumb trail.
    function initBreadcrumbsPasteNav() {
        const bar = elements.breadcrumbs;
        if (!bar) return;
        bar.addEventListener('click', (e) => {
            // Only react when the bar itself (not a breadcrumb chip) was clicked.
            if (e.target !== bar) return;
            if (bar.querySelector('.breadcrumb-path-input')) return;

            const input = document.createElement('input');
            input.type = 'text';
            input.className = 'breadcrumb-path-input';
            input.value = currentPath || '';
            input.placeholder = 'Paste an absolute path, then press Enter…';
            input.spellcheck = false;
            input.autocapitalize = 'off';
            input.autocomplete = 'off';

            const restore = () => renderBreadcrumbs(currentPath);
            input.addEventListener('keydown', (ev) => {
                if (ev.key === 'Enter') {
                    ev.preventDefault();
                    const target = input.value.trim();
                    if (target) loadDirectory(target); else restore();
                } else if (ev.key === 'Escape') {
                    ev.preventDefault();
                    restore();
                }
            });
            input.addEventListener('blur', restore);

            bar.innerHTML = '';
            bar.appendChild(input);
            input.focus();
            input.select();
        });
    }

    function previewFile(filePath, fileName) {
        const modal = document.createElement('div');
        modal.id = 'preview-modal';
        modal.style.position = 'fixed';
        modal.style.top = '0';
        modal.style.left = '0';
        modal.style.width = '100vw';
        modal.style.height = '100vh';
        modal.style.backgroundColor = 'var(--canvas-bg)';
        modal.style.backdropFilter = 'blur(8px)';
        modal.style.zIndex = '1000';
        modal.style.display = 'flex';
        modal.style.flexDirection = 'column';
        modal.style.padding = '20px';
        modal.style.boxSizing = 'border-box';
        modal.innerHTML = `
            <div style="display:flex; justify-content:space-between; align-items:center; border-bottom: 1px solid var(--border-color); padding-bottom: 10px; margin-bottom: 15px;">
                <h3 style="margin:0; font-size: 1.1rem; color: var(--accent-blue)">Preview: ${escapeHtml(fileName)}</h3>
                <div style="display:flex; gap:10px;">
                    <button id="modal-download-btn" class="btn" style="background-color: var(--bg-tertiary); border: 1px solid var(--border-color); color:var(--text-primary); min-height:44px;">Download</button>
                    <button id="modal-close-btn" class="icon-btn" style="width:44px; height:44px; font-size:1rem; display:flex; align-items:center; justify-content:center; border-radius:50%; background:none; border:none; color:var(--text-primary); cursor:pointer;">✕</button>
                </div>
            </div>
            <div id="modal-body" style="flex:1; overflow:auto; background-color:var(--input-bg); border: 1.5px solid var(--border-color); padding:15px; font-family: var(--font-mono); font-size:0.85rem; color:var(--ink-black); white-space:pre-wrap;">Loading file content...</div>
        `;
        document.body.appendChild(modal);
        modal.querySelector('#modal-close-btn').addEventListener('click', () => modal.remove());
        modal.querySelector('#modal-download-btn').addEventListener('click', () => triggerFileDownload(filePath));
        const escHandler = (e) => { if (e.key === 'Escape') { modal.remove(); document.removeEventListener('keydown', escHandler); } };
        document.addEventListener('keydown', escHandler);

        fetch(`/api/download?path=${encodeURIComponent(filePath)}`)
            .then(res => {
                if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                if (!res.ok) throw new Error('Failed to load file content');
                const contentType = res.headers.get('Content-Type') || '';
                if (contentType.includes('application/octet-stream') && !fileName.endsWith('.csv') && !fileName.endsWith('.log')) {
                    throw new Error('This file format is binary. Download it instead of previewing.');
                }
                return res.text();
            })
            .then(content => { modal.querySelector('#modal-body').textContent = content; })
            .catch(err => { modal.querySelector('#modal-body').innerHTML = `<span style="color:var(--accent-red)">Error: ${escapeHtml(err.message)}</span>`; });
    }

    function triggerFileDownload(filePath) {
        const url = `/api/download?path=${encodeURIComponent(filePath)}`;
        const a = document.createElement('a');
        a.href = url;
        a.download = filePath.split('/').pop();
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
    }

    function connectWebSocket() {
        if (socket) socket.close();
        const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsHost = window.location.hostname || 'localhost';
        const wsOverride = (localStorage.getItem('webui_ws_url') || '').trim();
        const wsUrl = wsOverride || `${wsProto}//${wsHost}:5001`;
        updateStatus('connecting');
        socket = new WebSocket(wsUrl);
        socket.onopen = () => { updateStatus('online'); reconnectDelay = 1000; if (reconnectTimeout) { clearTimeout(reconnectTimeout); reconnectTimeout = null; } };
        socket.onmessage = (event) => { handleWebSocketMessage(JSON.parse(event.data)); };
        socket.onclose = (event) => {
            if (event.code === 4001) { window.location.href = '/login'; return; }
            updateStatus('offline');
            socket = null;
            if (reconnectTimeout) clearTimeout(reconnectTimeout);
            reconnectTimeout = setTimeout(() => { reconnectDelay = Math.min(reconnectDelay * 2, maxReconnectDelay); connectWebSocket(); }, reconnectDelay);
        };
        socket.onerror = (err) => { console.error('WebSocket error:', err); socket.close(); };
    }

    function updateStatus(status) {
        // Legacy element (removed from the zine layout, kept for safety)
        if (elements.statusIndicator) {
            elements.statusIndicator.className = 'status-indicator';
            if (status === 'online') { elements.statusIndicator.classList.add('online'); elements.statusIndicator.textContent = 'Online'; }
            else if (status === 'connecting') { elements.statusIndicator.textContent = 'Connecting...'; }
            else { elements.statusIndicator.classList.add('offline'); elements.statusIndicator.textContent = 'Offline'; }
        }

        // Zine layout: footer text + footer dot + header live dot
        const statusText = document.getElementById('ws-status-text');
        const wsIndicator = document.getElementById('ws-indicator');
        const liveDot = document.getElementById('live-dot');
        const palette = {
            online: { color: 'var(--olive-green)', text: 'SECURE DIRECTORY CONNECTED', blink: true },
            connecting: { color: 'var(--turmeric-saffron)', text: 'ESTABLISHING LINK...', blink: true },
            offline: { color: 'var(--dusty-rose)', text: 'DIRECTORY OFFLINE', blink: false }
        };
        const state = palette[status] || palette.offline;
        if (statusText) statusText.textContent = state.text;
        [wsIndicator, liveDot].forEach(dot => {
            if (!dot) return;
            dot.style.backgroundColor = state.color;
            dot.classList.toggle('online', status === 'online');
            dot.classList.toggle('blinking', state.blink);
        });
    }

    function handleWebSocketMessage(data) {
        if (data.type === 'sync') { handleStateSync(data.state); if (data.consoles) seedBotConsoles(data.consoles); if (data.screencast) applyScreencastStatus(data.screencast); }
        else if (data.type === 'state') handleStateUpdate(data.state);
        else if (data.type === 'answer_delta') appendAnswerDelta(data.text || '', data.bot || null);
        else if (data.type === 'answer') { typewriteAnswerInPlaceholder(data.answer, true, data.files || null, data.bot || null); if (data.state) handleStateUpdate(data.state); }
        else if (data.type === 'error') { if (liveAgentMessageElement) finalizeThinkingPanel(liveAgentMessageElement); appendSystemMessage(`Error: ${data.message}`); if (data.state) handleStateUpdate(data.state); }
        else if (data.type === 'agent_event') handleAgentEvent(data.event);
        else if (data.type === 'approval_request') renderApprovalCard(data);
        // ── Bot Network Consolidation (Task 7) ──────────────────────────────
        else if (data.type === 'browser_frame') renderBrowserFrame(data);
        else if (data.type === 'browser_frame_error') setAutomationViewerStatus(data.message || 'Capture failed.', true);
        else if (data.type === 'action_result') handleActionResult(data);
        // ── Live CDP screencast (Issue F) ───────────────────────────────────
        else if (data.type === 'screencast_frame') renderScreencastFrame(data);
        else if (data.type === 'screencast_started') setScreencastActive(true, data.provider, data.following);
        else if (data.type === 'screencast_stopped') setScreencastActive(false);
        else if (data.type === 'screencast_error') { setScreencastActive(false); setAutomationViewerStatus(data.message || 'Screencast error.', true); }
        // ── Human-in-the-loop steering (Task 3) ─────────────────────────────
        else if (data.type === 'user_action_result') handleUserActionResult(data);
        // ── Unified spine: live step narration ──────────────────────────────
        else if (data.type === 'agent_step_begin') handleSpineBegin(data);
        else if (data.type === 'agent_step') handleSpineStep(data);
        else if (data.type === 'agent_answer') handleSpineAnswer(data);
    }

    // ── Unified spine narration (plumbing-first: append steps as plain lines;
    // rich step-cards + collapse-into-answer come in the follow-up round) ────
    let spineSteps = [];
    function handleSpineBegin(data) {
        spineSteps = [];
        appendSystemMessage(`▸ Spine: routing "${data.prompt}"…`);
    }
    function handleSpineStep(data) {
        spineSteps.push(data);
        const line = `  ${data.step}. [${data.surface}] saw: ${data.saw} → ${data.tool} → ${data.status}: ${data.summary}`;
        appendSystemMessage(line);
    }
    function handleSpineAnswer(data) {
        appendSystemMessage(`✓ [${data.surface}] (${data.status}, ${data.steps} steps): ${data.answer}`);
    }

    function handleStateSync(state) {
        if (!state) return;
        activeBot = state.bot || null;
        lastStateStep = state.step;
        currentLogsData = state.logs || [];
        if (state.step && state.step !== 'idle') {
            // A sync arrives on (re)connect/refresh. We must NOT fabricate a new
            // conversation here — that produced phantom "Active Research" / single
            // -message convos when the prompt couldn't be parsed from the logs.
            // Conversations are only ever created from the send handler.
            let parsedPrompt = null;
            if (state.logs && state.logs.length > 0) {
                for (const line of state.logs) {
                    const match = line.match(/^Starting task.*for:\s*'(.*)'$/);
                    if (match) { parsedPrompt = match[1]; break; }
                }
            }

            // Prefer an existing conversation whose prompt matches the live turn;
            // otherwise fall back to whatever conversation is already active.
            let targetConvoId = null;
            if (parsedPrompt) {
                Object.values(conversations).forEach(convo => {
                    if (convo.prompt === parsedPrompt && convo.messages.length > 0) targetConvoId = convo.id;
                });
            }
            if (!targetConvoId && activeConversationId && conversations[activeConversationId]) {
                targetConvoId = activeConversationId;
            }

            if (targetConvoId) {
                activeConversationId = targetConvoId;
                conversations[activeConversationId].logs = state.logs || [];
                conversations[activeConversationId].steps = state.steps || {};
                conversations[activeConversationId].step = state.step;
                saveConversationsNow();
                renderHistoryList();
            }
            // If there's no matching/active convo, just show the live stream
            // transiently without persisting a stray conversation.
            currentStepsData = state.steps || {};
            loadActiveConversation();
        } else {
            loadActiveConversation();
        }
        applyUIStepState(state.step);
        if (Object.values(currentStepsData).some(data => data.status === 'active')) startStepTimer();
        else stopStepTimer();
    }

    function handleStateUpdate(state) {
        if (!state) return;
        activeBot = state.bot || null;
        currentLogsData = state.logs || [];
        if (activeConversationId && conversations[activeConversationId]) {
            conversations[activeConversationId].logs = state.logs || [];
            conversations[activeConversationId].steps = state.steps || {};
            conversations[activeConversationId].step = state.step;
            saveConversations();
        }
        currentStepsData = state.steps || {};
        updateThinkingBlock(currentStepsData, state.logs || [], state.step, state.bot || null);
        applyUIStepState(state.step);

        if (state.step === 'cancelled' || state.step === 'error' || state.step === 'complete') {
            // Finalize the tracked live card if there is one…
            if (liveAgentMessageElement) {
                finalizeThinkingPanel(liveAgentMessageElement);
                delete liveAgentMessageElement.dataset.streaming;
                liveAgentMessageElement = null;
            }
            // …AND sweep the whole container for ANY orphan loading state. On the
            // research-mode path the bouncing ■■■ (.agent-typing-indicator) and the
            // streaming flag can live on a card that isn't the tracked element (or
            // the tracked element was already null), so a guard on liveAgentMessageElement
            // alone leaves the bubble "bubbling" forever. This makes a stuck loader impossible.
            if (state.step !== 'complete') {  // 'complete' is finalized by the answer path
                clearOrphanLoaders();
            }
        }

        if (Object.values(currentStepsData).some(data => data.status === 'active')) startStepTimer();
        else stopStepTimer();
    }

    function applyUIStepState(step) {
        lastStateStep = step;
        const isRunning = step === 'starting' || step === 'running';
        if (elements.chatInput) elements.chatInput.disabled = isRunning;
        if (elements.attachBtn) elements.attachBtn.disabled = isRunning;
        if (elements.sendBtn) {
            if (isRunning) {
                elements.sendBtn.classList.add('stop-active');
                elements.sendBtn.innerHTML = '■ HALT';
                elements.sendBtn.title = 'Cancel query';
            } else {
                elements.sendBtn.classList.remove('stop-active');
                elements.sendBtn.innerHTML = 'EXECUTE';
                elements.sendBtn.title = 'Send query';
            }
            elements.sendBtn.disabled = false;
        }
        if (isRunning) {
            if (elements.scaffoldingChips) { elements.scaffoldingChips.style.pointerEvents = 'none'; elements.scaffoldingChips.style.opacity = '0.5'; }
        } else {
            if (elements.scaffoldingChips) { elements.scaffoldingChips.style.pointerEvents = ''; elements.scaffoldingChips.style.opacity = '1'; }
            stopStepTimer();
            if (!isTypewriterActive) liveAgentMessageElement = null;
        }
    }

    function initEvents() {
        initHermesModelControls();
        initHermesOverlayControls();
        initBreadcrumbsPasteNav();
        function resetInputAfterSend() {
            elements.chatInput.value = '';
            elements.chatInput.rows = 1;
            elements.chatInput.style.height = 'auto';
            currentStepsData = {};
            currentLogsData = [];
            applyUIStepState('starting');
            loadActiveConversation();
        }

        if (elements.chatInputForm) {
            elements.chatInputForm.addEventListener('submit', (e) => {
                e.preventDefault();
                const isRunning = lastStateStep === 'starting' || lastStateStep === 'running';
                if (isRunning) { if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'stop' })); return; }
                const prompt = elements.chatInput.value.trim();
                if (!prompt || isUploading) return;
                if (!socket || socket.readyState !== WebSocket.OPEN) { appendSystemMessage("Cannot send query. WebSocket is disconnected."); return; }
                const cmdMatch = prompt.match(/^\/(login|verify|invalidate|new-chat|skill-save)(?:\s+(\S+))?(?:\s+(\S+))?\s*$/i);
                if (!activeConversationId || !conversations[activeConversationId]) createNewConversation(prompt);
                else appendUserMessage(prompt, true);
                if (cmdMatch) {
                    const command = cmdMatch[1].toLowerCase();
                    const payload = { type: 'command', command: command, provider: cmdMatch[2] || null };
                    if (command === 'skill-save') {
                        payload.category = cmdMatch[2] || null;
                        payload.name = cmdMatch[3] || null;
                        // The skill is distilled from this conversation — send a generous slice
                        const skillHistory = conversations[activeConversationId]?.messages ?? [];
                        payload.history = skillHistory.slice(-30).map(msg => ({
                            sender: msg.sender,
                            text: (msg.text || '').length > 4000 ? msg.text.slice(0, 4000) + '\n... [truncated]' : (msg.text || '')
                        }));
                    }
                    socket.send(JSON.stringify(payload));
                    resetInputAfterSend();
                    return;
                }
                // Unified-spine route: "/spine <request>" or "/do <request>".
                // One door — routes to web/code and streams each step live.
                // Additive: the normal query path below is unchanged.
                const spineMatch = prompt.match(/^\/(spine|do)\s+([\s\S]+)$/i);
                if (spineMatch) {
                    spineSteps = [];
                    socket.send(JSON.stringify({ type: 'spine', prompt: spineMatch[2].trim() }));
                    resetInputAfterSend();
                    return;
                }
                const researchMode = false;
                const channel = elements.chatChannelSelect ? elements.chatChannelSelect.value : 'common';
                const fullHistory = conversations[activeConversationId]?.messages ?? [];
                const history = fullHistory.slice(-20).map(msg => ({ sender: msg.sender, text: (msg.text || '').length > 2000 ? msg.text.slice(0, 2000) + '\n... [truncated]' : (msg.text || '') }));
                const sendQuery = (filePaths) => {
                    socket.send(JSON.stringify({ type: 'query', prompt: prompt, researchMode: researchMode, history: history, filePaths: filePaths || [], injectContext: settings.injectContext !== false, channel: channel }));
                    resetInputAfterSend();
                };
                if (pendingFiles.length > 0) {
                    applyUIStepState('starting');
                    uploadPendingFiles().then(paths => sendQuery(paths)).catch(err => { appendSystemMessage(`File upload failed: ${err.message}`); applyUIStepState('idle'); });
                } else sendQuery();
            });
        }

        // Always-visible navbar "+" new-session button (sidebar one is hidden on mobile).
        const newChatNavBtn = document.getElementById('new-chat-nav-btn');
        if (newChatNavBtn) newChatNavBtn.addEventListener('click', () => { selectConversation(null); if (window.innerWidth < 1024) setMobileView('workspace'); });
        if (elements.chatChannelSelect) {
            elements.chatChannelSelect.addEventListener('change', () => {
                if (activeConversationId && conversations[activeConversationId]) {
                    conversations[activeConversationId].channel = elements.chatChannelSelect.value;
                    saveConversations();
                }
            });
        }
        if (elements.chatInput) {
            elements.chatInput.addEventListener('input', () => {
                elements.chatInput.style.height = 'auto';
                elements.chatInput.style.height = `${elements.chatInput.scrollHeight}px`;
                updateMentionAutocomplete();
            });
            elements.chatInput.addEventListener('keydown', (e) => {
                // Let the @mention popup intercept navigation/selection keys first.
                if (mentionState.open && handleMentionKeydown(e)) return;
                if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); elements.chatInputForm.dispatchEvent(new Event('submit')); }
            });
            elements.chatInput.addEventListener('blur', () => setTimeout(closeMentionAutocomplete, 120));
        }
        if (elements.attachBtn && elements.fileInput) { elements.attachBtn.addEventListener('click', () => elements.fileInput.click()); elements.fileInput.addEventListener('change', () => { addPendingFiles(elements.fileInput.files); elements.fileInput.value = ''; }); }
        if (elements.chatPanel) {
            ['dragenter', 'dragover'].forEach(evt => elements.chatPanel.addEventListener(evt, (e) => { e.preventDefault(); if (elements.chatInputForm) elements.chatInputForm.classList.add('drag-active'); }));
            ['dragleave', 'drop'].forEach(evt => elements.chatPanel.addEventListener(evt, (e) => { e.preventDefault(); if (elements.chatInputForm) elements.chatInputForm.classList.remove('drag-active'); }));
            elements.chatPanel.addEventListener('drop', (e) => { if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) addPendingFiles(e.dataTransfer.files); });
        }
        if (elements.scaffoldingChips) elements.scaffoldingChips.addEventListener('click', (e) => { const chip = e.target.closest('.chip'); if (!chip) return; const prompt = chip.getAttribute('data-prompt'); if (elements.chatInput) { elements.chatInput.value = prompt; elements.chatInput.focus(); } });
        if (elements.menuBtn) {
            elements.menuBtn.addEventListener('click', () => {
                const container = document.querySelector('.app-container');
                if (container) container.classList.toggle('sidebar-collapsed');
            });
        }
        if (elements.closeSidebarBtn) {
            elements.closeSidebarBtn.addEventListener('click', () => {
                if (window.innerWidth < 1024) {
                    setMobileView('workspace');
                } else {
                    const container = document.querySelector('.app-container');
                    if (container) container.classList.add('sidebar-collapsed');
                }
            });
        }
        if (elements.filesToggleBtn) {
            elements.filesToggleBtn.addEventListener('click', () => {
                const drawer = document.getElementById('file-drawer');
                if (!drawer) return;
                const isOpen = drawer.classList.contains('file-drawer-open');
                if (isOpen) {
                    drawer.classList.remove('file-drawer-open');
                } else {
                    drawer.classList.add('file-drawer-open');
                    loadDirectory(currentPath || ''); // refresh on open
                }
            });
        }
        // Close drawer when clicking outside it
        document.addEventListener('click', (e) => {
            const drawer = document.getElementById('file-drawer');
            if (!drawer || !drawer.classList.contains('file-drawer-open')) return;
            if (!drawer.contains(e.target) && e.target.id !== 'files-toggle-btn' && !e.target.closest('#files-toggle-btn')) {
                drawer.classList.remove('file-drawer-open');
            }
        });
        // Drawer close button
        const fileDrawerClose = document.getElementById('file-drawer-close');
        if (fileDrawerClose) {
            fileDrawerClose.addEventListener('click', () => {
                const drawer = document.getElementById('file-drawer');
                if (drawer) drawer.classList.remove('file-drawer-open');
            });
        }
        // Backdrop click closes drawer
        const fileDrawerBackdrop = document.getElementById('file-drawer-backdrop');
        if (fileDrawerBackdrop) {
            fileDrawerBackdrop.addEventListener('click', () => {
                const drawer = document.getElementById('file-drawer');
                if (drawer) drawer.classList.remove('file-drawer-open');
            });
        }


        if (elements.settingTheme) elements.settingTheme.addEventListener('change', () => { settings.lightTheme = elements.settingTheme.checked; settings.theme = settings.lightTheme ? 'light' : 'dark'; saveSettings(); applyTheme(); });

        if (elements.settingInjectContext) elements.settingInjectContext.addEventListener('change', () => { settings.injectContext = elements.settingInjectContext.checked; saveSettings(); });
        if (elements.settingAppName) elements.settingAppName.addEventListener('change', () => { settings.appDisplayName = elements.settingAppName.value.trim() || 'RESEARCH_ASSISTANT'; saveSettings(); applyAppName(); });
        if (elements.skillsSearch) elements.skillsSearch.addEventListener('input', () => renderSkillsCatalog());
        const themeToggle = document.getElementById('theme-toggle');
        if (themeToggle) themeToggle.addEventListener('click', () => {
            const currentIsDark = settings.theme === 'dark' || (!settings.theme && settings.lightTheme === false);
            settings.theme = currentIsDark ? 'light' : 'dark';
            settings.lightTheme = !currentIsDark;
            saveSettings();
            applyTheme();
        });
        document.querySelectorAll('.mobile-tab').forEach(tab => tab.addEventListener('click', () => setMobileView(tab.getAttribute('data-view'))));

        
        // Collapsible sections click delegation
        document.addEventListener('click', (e) => {
            const header = e.target.closest('.ops-collapsible-header');
            if (header) {
                const section = header.closest('.ops-collapsible-section');
                if (section) {
                    toggleCollapsibleSection(section);
                }
            }
        });

        initClock();
        if (elements.messagesContainer) {
            elements.messagesContainer.addEventListener('click', (e) => {
                const copyBtn = e.target.closest('.message-copy-btn');
                if (copyBtn) {
                    e.stopPropagation();
                    const bubble = copyBtn.closest('.message-content');
                    if (bubble) {
                        const textToCopy = bubble.dataset.rawText || bubble.textContent.trim();
                        copyToClipboard(textToCopy).then(() => {
                            showNotification('Copied to clipboard');
                        }).catch(err => {
                            console.error('Failed to copy text: ', err);
                        });
                    }
                    return;
                }
            });
        }
    }

    function toggleCollapsibleSection(section, forceState) {
        if (!section) return;
        const isOpen = forceState !== undefined ? forceState : section.classList.contains('collapsed');
        const header = section.querySelector('.ops-collapsible-header');
        
        if (isOpen) {
            section.classList.remove('collapsed');
            section.classList.add('open');
            if (header) header.setAttribute('aria-expanded', 'true');
            
            // Trigger lazy loading
            const id = section.id;
            if (id === 'section-bot-customization') {
                loadBotConfig();
            } else if (id === 'section-hermes-model') {
                loadHermesModel();
            } else if (id === 'section-general') {
                syncGeneralSettingsFields();
            } else if (id === 'section-user-profile') {
                loadMemories('USER');
            } else if (id === 'section-system-learnings') {
                loadMemories('MEMORY');
            } else if (id === 'section-skills') {
                loadSkills();
            }
        } else {
            section.classList.remove('open');
            section.classList.add('collapsed');
            if (header) header.setAttribute('aria-expanded', 'false');
        }
    }

    function syncGeneralSettingsFields() {
        const currentIsDark = settings.theme === 'dark' || (!settings.theme && settings.lightTheme === false);
        if (elements.settingTheme) elements.settingTheme.checked = !currentIsDark;

        if (elements.settingInjectContext) elements.settingInjectContext.checked = settings.injectContext !== false;
        if (elements.settingAppName) elements.settingAppName.value = settings.appDisplayName || 'RESEARCH_ASSISTANT';
    }

    function loadMemories(fileKey) {
        const editorContainer = document.getElementById(`memory-editor-${fileKey}`);
        if (editorContainer) editorContainer.innerHTML = '<div style="padding:20px; font-family:var(--font-mono); font-size:0.9rem;">Loading memories...</div>';
        fetch('/api/memories')
            .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } if (!res.ok) throw new Error('Failed to load memories'); return res.json(); })
            .then(data => { memoryFilesState = data; renderMemoryEditor(fileKey); })
            .catch(err => { if (editorContainer) editorContainer.innerHTML = `<div style="padding:20px; color:var(--accent-red); font-family:var(--font-mono); font-size:0.9rem;">Error: ${escapeHtml(err.message)}</div>`; });
    }

    function renderMemoryEditor(fileKey) {
        const editorContainer = document.getElementById(`memory-editor-${fileKey}`);
        if (!editorContainer) return;
        const fileData = memoryFilesState[fileKey];
        if (!fileData) return;
        editorContainer.innerHTML = '';
        const blocks = fileData.blocks || [];
        const mtime = fileData.mtime;
        const listContainer = document.createElement('div');
        listContainer.className = 'memory-blocks-list';
        listContainer.style.display = 'flex';
        listContainer.style.flexDirection = 'column';
        listContainer.style.gap = '15px';
        listContainer.style.marginBottom = '20px';
        blocks.forEach((blockText, index) => {
            const card = document.createElement('div');
            card.className = 'memory-block-card';
            card.style.border = '1px solid var(--border-color)';
            card.style.padding = '15px';
            card.style.backgroundColor = 'var(--bg-tertiary)';
            const textarea = document.createElement('textarea');
            textarea.className = 'settings-input memory-textarea';
            textarea.value = blockText;
            textarea.style.width = '100%';
            textarea.style.minHeight = '80px';
            textarea.style.fontFamily = 'var(--font-mono)';
            const autoGrow = () => { textarea.style.height = 'auto'; textarea.style.height = `${textarea.scrollHeight + 4}px`; };
            textarea.addEventListener('input', autoGrow);
            const deleteBtn = document.createElement('button');
            deleteBtn.className = 'btn';
            deleteBtn.style.color = 'var(--accent-red)';
            deleteBtn.textContent = 'Delete Block';
            deleteBtn.addEventListener('click', () => { blocks.splice(index, 1); renderMemoryEditor(fileKey); });
            card.appendChild(textarea);
            card.appendChild(deleteBtn);
            listContainer.appendChild(card);
            setTimeout(autoGrow, 0);
        });
        const addBtn = document.createElement('button');
        addBtn.className = 'btn';
        addBtn.textContent = '＋ Add Block';
        addBtn.addEventListener('click', () => { blocks.push(''); renderMemoryEditor(fileKey); });
        const saveBtn = document.createElement('button');
        saveBtn.className = 'btn';
        saveBtn.textContent = `Save ${fileKey}.md`;
        saveBtn.style.backgroundColor = 'var(--accent-blue)';
        saveBtn.style.color = '#fff';
        saveBtn.addEventListener('click', () => {
            const updatedBlocks = Array.from(listContainer.querySelectorAll('.memory-textarea')).map(ta => ta.value.trim()).filter(Boolean);
            saveBtn.disabled = true;
            fetch('/api/memories', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ file: fileKey, blocks: updatedBlocks, expected_mtime: mtime }) })
                .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } if (!res.ok) throw new Error('Failed to save'); return res.json(); })
                .then(resData => { showNotification('Saved'); memoryFilesState[fileKey].mtime = resData.mtime; renderMemoryEditor(fileKey); })
                .catch(err => alert(err.message))
                .finally(() => saveBtn.disabled = false);
        });
        editorContainer.appendChild(listContainer);
        editorContainer.appendChild(addBtn);
        editorContainer.appendChild(saveBtn);
    }

    function loadSkills() {
        if (skillsCatalogData) { renderSkillsCatalog(); return; }
        fetch('/api/skills')
            .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } return res.json(); })
            .then(data => { skillsCatalogData = data.skills || []; renderSkillsCatalog(); })
            .catch(err => console.error(err));
    }

    // ---- Hermes rosy overlay: opacity slider + image upload -----------------
    function applyHermesOverlayOpacity(pct) {
        const v = Math.max(0, Math.min(100, parseInt(pct, 10) || 0));
        document.documentElement.style.setProperty('--hermes-overlay-opacity', (v / 100).toFixed(2));
        const label = document.getElementById('hermes-overlay-opacity-val');
        if (label) label.textContent = v + '%';
    }

    function initHermesOverlayControls() {
        // Restore saved opacity.
        let saved = 40;
        try { const s = JSON.parse(localStorage.getItem('webui_settings') || '{}'); if (typeof s.hermesOverlayOpacity === 'number') saved = s.hermesOverlayOpacity; } catch (e) {}
        const slider = document.getElementById('setting-hermes-overlay');
        if (slider) {
            slider.value = saved;
            applyHermesOverlayOpacity(saved);
            slider.addEventListener('input', () => {
                applyHermesOverlayOpacity(slider.value);
                try { const s = JSON.parse(localStorage.getItem('webui_settings') || '{}'); s.hermesOverlayOpacity = parseInt(slider.value, 10); localStorage.setItem('webui_settings', JSON.stringify(s)); } catch (e) {}
            });
        } else {
            applyHermesOverlayOpacity(saved);
        }
        // Cache-bust the overlay image so a freshly-uploaded one shows immediately.
        try { const s = JSON.parse(localStorage.getItem('webui_settings') || '{}'); if (s.hermesOverlayVersion) document.documentElement.style.setProperty('--hermes-overlay-img', `url('assets/rosy-overlay.png?v=${s.hermesOverlayVersion}')`); } catch (e) {}

        const upBtn = document.getElementById('hermes-overlay-upload-btn');
        const fileInput = document.getElementById('hermes-overlay-file');
        const status = document.getElementById('hermes-overlay-upload-status');
        if (upBtn && fileInput) {
            upBtn.addEventListener('click', () => fileInput.click());
            fileInput.addEventListener('change', () => {
                const file = fileInput.files && fileInput.files[0];
                if (!file) return;
                if (status) status.textContent = 'uploading…';
                const fd = new FormData();
                fd.append('image', file, file.name);
                fetch('/api/hermes/overlay', { method: 'POST', body: fd })
                    .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('auth'); } return res.json(); })
                    .then(d => {
                        if (d.ok) {
                            const ver = Date.now();
                            document.documentElement.style.setProperty('--hermes-overlay-img', `url('assets/rosy-overlay.png?v=${ver}')`);
                            try { const s = JSON.parse(localStorage.getItem('webui_settings') || '{}'); s.hermesOverlayVersion = ver; localStorage.setItem('webui_settings', JSON.stringify(s)); } catch (e) {}
                            if (status) status.textContent = '✓ updated';
                        } else if (status) status.textContent = '✗ ' + (d.error || 'failed');
                    })
                    .catch(err => { if (status) status.textContent = '✗ ' + err; })
                    .finally(() => { fileInput.value = ''; });
            });
        }
    }

    // ---- Hermes model picker (provider-agnostic, credential-aware) ----------
    let hermesSelectedProvider = null;

    function loadHermesModel() {
        // Show the currently active model.
        fetch('/api/hermes/active')
            .then(r => r.json())
            .then(d => {
                const el = document.getElementById('hermes-active-model');
                if (el) el.textContent = d && d.provider
                    ? `${d.provider} · ${d.model}` : (d.error ? `error: ${d.error}` : '(unset)');
            }).catch(() => {});
        // List providers (with key status), then live-validate each present one.
        const list = document.getElementById('hermes-provider-list');
        if (list) list.innerHTML = '<span style="opacity:0.6; font-size:12px;">loading…</span>';
        fetch('/api/hermes/providers')
            .then(r => r.json())
            .then(rows => renderHermesProviders(Array.isArray(rows) ? rows : []))
            .catch(err => { if (list) list.textContent = 'failed to load providers'; console.error(err); });
    }

    function renderHermesProviders(rows) {
        const list = document.getElementById('hermes-provider-list');
        if (!list) return;
        list.innerHTML = '';

        // Map all status values (including the new precise ones) to dot + label.
        function statusDisplay(status, detail) {
            const detailStr = detail ? ` — ${detail}` : '';
            switch (status) {
                case 'green':         return { dot: '\uD83D\uDFE2', label: `verified${detailStr}` };
                case 'red':           return { dot: '\uD83D\uDD34', label: detail || 'key rejected' };
                case 'grey':          return { dot: '\u26AA', label: detail || 'no key — add one' };
                case 'timeout':       return { dot: '\uD83D\DFE1', label: detail || 'unreachable / timed out' };
                case 'incompatible':  return { dot: '\uD83D\uDD34', label: detail || 'not OpenAI-compatible' };
                case 'unknown':       return { dot: '\u26AB', label: detail || 'unknown' };
                default:              return { dot: '\u26AB', label: detail || status };
            }
        }

        // Only providers that have a key present are pickable; show others greyed
        // so the owner knows what to add a key for.
        const withKey = rows.filter(r => r.has_key);
        const without = rows.filter(r => !r.has_key && (r.env_vars || []).length);
        const mk = (r, pickable) => {
            const row = document.createElement('button');
            row.type = 'button';
            row.className = 'settings-input';
            row.style.cssText = 'display:flex; align-items:center; justify-content:space-between; gap:8px; cursor:' + (pickable ? 'pointer' : 'default') + '; width:100%; text-align:left; opacity:' + (pickable ? '1' : '0.55') + ';';
            // Start with a pending dot; live-validate will replace it.
            const pendingDot = r.has_key ? '\u23F3' : '\u26AA';
            const pendingDetail = r.has_key ? 'validating…' : 'no key — add one';
            const detailSpan = `<span data-detail style="font-family:var(--font-mono);font-size:10px;opacity:0.75;">${pendingDot} ${pendingDetail}</span>`;
            row.innerHTML = `<span>${r.label}</span>${detailSpan}`;
            if (pickable) {
                row.addEventListener('click', () => selectHermesProvider(r.id, row));
                if (r.has_key) {
                    // Live-validate and update the detail span in-place.
                    fetch('/api/hermes/validate?provider=' + encodeURIComponent(r.id))
                        .then(x => x.json())
                        .then(v => {
                            const d = row.querySelector('[data-detail]');
                            if (!d) return;
                            const { dot, label } = statusDisplay(v.status, v.detail);
                            d.textContent = `${dot} ${label}`;
                        }).catch(() => {
                            const d = row.querySelector('[data-detail]');
                            if (d) d.textContent = '\u26AB unreachable';
                        });
                }
            }
            list.appendChild(row);
        };
        withKey.forEach(r => mk(r, true));
        if (without.length) {
            const hdr = document.createElement('p');
            hdr.style.cssText = 'font-size:11px; opacity:0.55; margin:8px 0 2px;';
            hdr.textContent = 'no key set (pick to add one):';
            list.appendChild(hdr);
            without.forEach(r => mk(r, true)); // pickable so you can add a key
        }
        if (!rows.length) list.innerHTML = '<span style="opacity:0.6; font-size:12px;">no providers found</span>';
    }

    function selectHermesProvider(providerId, rowEl) {
        hermesSelectedProvider = providerId;
        document.querySelectorAll('#hermes-provider-list button').forEach(b =>
            b.style.outline = '');
        if (rowEl) rowEl.style.outline = '2px solid var(--accent, #c97b8a)';
        const sel = document.getElementById('hermes-model-select');
        const btn = document.getElementById('hermes-switch-btn');
        if (sel) { sel.disabled = true; sel.innerHTML = '<option>loading models…</option>'; }
        if (btn) btn.disabled = true;
        fetch('/api/hermes/models?provider=' + encodeURIComponent(providerId))
            .then(r => r.json())
            .then(d => {
                const models = (d && d.models) || [];
                if (!sel) return;
                if (!models.length) {
                    sel.innerHTML = `<option value="">${d.error ? 'error: ' + d.error : 'no models (check key)'}</option>`;
                    sel.disabled = true; return;
                }
                sel.innerHTML = models.map(m =>
                    `<option value="${m.id}">${m.label || m.id}</option>`).join('');
                sel.disabled = false;
                if (btn) btn.disabled = false;
            }).catch(err => { if (sel) sel.innerHTML = '<option>failed to load</option>'; console.error(err); });
    }

    function initHermesModelControls() {
        const switchBtn = document.getElementById('hermes-switch-btn');
        if (switchBtn) switchBtn.addEventListener('click', () => {
            const sel = document.getElementById('hermes-model-select');
            const status = document.getElementById('hermes-switch-status');
            if (!hermesSelectedProvider || !sel || !sel.value) return;
            const model = sel.value;
            if (status) { status.style.color = ''; status.textContent = 'switching…'; }
            fetch('/api/hermes/model', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ provider: hermesSelectedProvider, model }),
            }).then(r => r.json()).then(d => {
                if (status) {
                    if (d.ok) {
                        status.style.color = '#2faa55';
                        status.textContent = `✓ Hermes now uses ${d.active.provider} · ${d.active.model}`;
                        const am = document.getElementById('hermes-active-model');
                        if (am) am.textContent = `${d.active.provider} · ${d.active.model}`;
                    } else {
                        status.style.color = '#d8483f';
                        status.textContent = '✗ ' + (d.error || 'switch failed');
                    }
                }
            }).catch(err => { if (status) { status.style.color = '#d8483f'; status.textContent = '✗ ' + err; } });
        });

        const keyBtn = document.getElementById('hermes-key-save-btn');
        if (keyBtn) keyBtn.addEventListener('click', () => {
            const input = document.getElementById('hermes-key-input');
            const status = document.getElementById('hermes-key-status');
            if (!hermesSelectedProvider) { if (status) { status.style.color = '#d8483f'; status.textContent = 'pick a provider first'; } return; }
            if (!input || !input.value.trim()) return;
            if (status) { status.style.color = ''; status.textContent = 'saving key…'; }
            fetch('/api/hermes/key', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ provider: hermesSelectedProvider, key: input.value.trim() }),
            }).then(r => r.json()).then(d => {
                input.value = '';  // never keep the key in the field
                if (status) {
                    if (d.ok) {
                        status.style.color = d.status === 'green' ? '#2faa55' : '#c79a3a';
                        status.textContent = d.status === 'green'
                            ? `✓ key saved & verified (${d.stored_as})`
                            : `key saved (${d.stored_as}) — validation: ${d.status} (${d.detail || ''})`;
                        loadHermesModel();  // refresh provider statuses
                    } else {
                        status.style.color = '#d8483f';
                        status.textContent = '✗ ' + (d.error || 'save failed');
                    }
                }
            }).catch(err => { if (status) { status.style.color = '#d8483f'; status.textContent = '✗ ' + err; } });
        });
    }

    function renderSkillsCatalog() {
        const catalogContainer = elements.skillsCatalog;
        if (!catalogContainer) return;
        catalogContainer.innerHTML = '';
        const filter = elements.skillsSearch?.value.trim().toLowerCase() || '';
        const matches = skillsCatalogData.filter(s =>
            (s.name || '').toLowerCase().includes(filter) ||
            (s.description || '').toLowerCase().includes(filter) ||
            (s.category || '').toLowerCase().includes(filter) ||
            (s.tags || []).some(t => t.toLowerCase().includes(filter))
        );
        if (matches.length === 0) {
            catalogContainer.innerHTML = '<div class="empty-state" style="padding:10px; font-style:italic; opacity:0.7;">No skills match.</div>';
            return;
        }
        matches.forEach(skill => {
            const card = document.createElement('div');
            card.className = 'specimen-card';

            const head = document.createElement('div');
            head.className = 'skill-card-head';
            const badge = document.createElement('span');
            badge.className = 'skill-category-badge';
            badge.textContent = `[${skill.category || 'misc'}]`;
            const title = document.createElement('span');
            title.className = 'specimen-title';
            title.textContent = skill.name || skill.path;
            head.appendChild(badge);
            head.appendChild(title);
            if (skill.version) {
                const version = document.createElement('span');
                version.className = 'skill-version';
                version.textContent = `v${skill.version}`;
                head.appendChild(version);
            }
            card.appendChild(head);

            if (skill.description) {
                const desc = document.createElement('div');
                desc.className = 'skill-description';
                desc.textContent = skill.description;
                card.appendChild(desc);
            }

            // Click to expand: lazily fetch the full SKILL.md into a collapsible block
            card.addEventListener('click', () => {
                const existing = card.querySelector('.skill-doc-body');
                if (existing) { existing.remove(); return; }
                const docBody = document.createElement('div');
                docBody.className = 'skill-doc-body';
                docBody.textContent = 'Loading documentation...';
                card.appendChild(docBody);
                fetch(`/api/skills?full=${encodeURIComponent(skill.path + '/SKILL.md')}`)
                    .then(res => {
                        if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                        if (!res.ok) throw new Error(`Failed to load documentation (${res.status})`);
                        return res.text();
                    })
                    .then(text => { docBody.textContent = text; })
                    .catch(err => { docBody.textContent = `Error: ${err.message}`; });
            });
            catalogContainer.appendChild(card);
        });
    }

    // ---------------------------------------------------------
    // Deep Bot Customization Editor — per-bot model + provider config
    // ---------------------------------------------------------
    const BOT_META = {
        gateway: { name: 'IM MINKOOK', role: 'GATEWAY // EVENT DIRECTOR' },
        openclaw: { name: 'FASHION', role: 'OPENCLAW // DIRECT INFERENCE' },
        bridge: { name: 'ROKETPUNCHABLUU', role: 'BRIDGE // LOCAL EXECUTION' }
    };

    // Resolve a bot's effective name/pfp/initial from the loaded config,
    // falling back to BOT_META defaults. Used by chat bubbles + the editor.
    function getBotIdentity(botKey) {
        const key = (botKey || '').toLowerCase();
        const meta = BOT_META[key];
        const cfg = botConfigData && botConfigData.bots ? botConfigData.bots[key] : null;
        const defaultName = (cfg && cfg.defaultName) || (meta && meta.name) || (key ? key.toUpperCase() : 'AGENT');
        const name = (cfg && cfg.effectiveName) || defaultName;
        return {
            name,
            pfpUrl: cfg ? cfg.pfpUrl : null,
            initial: (cfg && cfg.initial) || name.slice(0, 1).toUpperCase(),
            role: meta ? meta.role : ''
        };
    }

    function renderAvatarInto(box, botKey, cfg) {
        box.innerHTML = '';
        box.classList.add('bot-avatar');
        box.dataset.bot = botKey;
        const ident = cfg ? { pfpUrl: cfg.pfpUrl, initial: cfg.initial } : getBotIdentity(botKey);
        if (ident.pfpUrl) {
            const img = document.createElement('img');
            img.src = ident.pfpUrl;
            img.alt = botKey;
            img.className = 'bot-avatar-img';
            box.appendChild(img);
        } else {
            const span = document.createElement('span');
            span.className = 'bot-avatar-initial';
            span.textContent = ident.initial || (botKey ? botKey[0].toUpperCase() : '?');
            box.appendChild(span);
            box.classList.add('bot-avatar-' + botKey);
        }
    }

    function uploadBotAvatar(botKey, file, btn, avatarBox) {
        const original = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'UPLOADING…';
        const fd = new FormData();
        fd.append('image', file, file.name);
        fetch(`/api/botconfig/avatar?bot=${encodeURIComponent(botKey)}`, { method: 'POST', body: fd })
            .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } return res.json().then(d => ({ ok: res.ok, d })); })
            .then(({ ok, d }) => {
                if (!ok) throw new Error(d.error || 'Upload failed');
                botConfigData = d;
                showNotification(`${getBotIdentity(botKey).name} photo updated`);
                renderBotConfigEditor();
                refreshChatAvatars();
            })
            .catch(err => { showNotification(`Error: ${err.message}`); btn.disabled = false; btn.textContent = original; });
    }

    // Re-point any rendered chat-bubble avatars at the latest pfp.
    function refreshChatAvatars() {
        document.querySelectorAll('.message-author-row .bot-avatar[data-bot]').forEach(box => {
            renderAvatarInto(box, box.dataset.bot, botConfigData && botConfigData.bots ? botConfigData.bots[box.dataset.bot] : null);
        });
        document.querySelectorAll('.message-author-name[data-bot]').forEach(el => {
            el.textContent = getBotIdentity(el.dataset.bot).name;
        });
    }

    function loadBotConfig(forEditor) {
        const apply = (data) => {
            botConfigData = data;
            if (forEditor !== false) renderBotConfigEditor();
        };
        if (forEditor !== false && elements.botConfigEditor) {
            elements.botConfigEditor.innerHTML = '<div style="padding:12px; font-family:var(--font-mono); font-size:11px; opacity:0.7;">Loading bot configuration…</div>';
        }
        return fetch('/api/botconfig')
            .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } if (!res.ok) throw new Error('Failed to load bot config'); return res.json(); })
            .then(data => { apply(data); return data; })
            .catch(err => { if (forEditor !== false && elements.botConfigEditor) elements.botConfigEditor.innerHTML = `<div style="padding:12px; color:var(--accent-red); font-family:var(--font-mono); font-size:11px;">Error: ${escapeHtml(err.message)}</div>`; });
    }

    function buildSelectFromCatalog(items, selectedId, includeBlank) {
        const select = document.createElement('select');
        select.setAttribute('data-zine-dropdown', 'down');
        if (includeBlank) {
            const blank = document.createElement('option');
            blank.value = '';
            blank.textContent = '— DEFAULT —';
            select.appendChild(blank);
        }
        (items || []).forEach(item => {
            const opt = document.createElement('option');
            opt.value = item.id;
            opt.textContent = item.label || item.id;
            if (item.id === selectedId) opt.selected = true;
            select.appendChild(opt);
        });
        if (includeBlank && !selectedId) select.value = '';
        return select;
    }

    function renderBotConfigEditor() {
        const container = elements.botConfigEditor;
        if (!container || !botConfigData) return;
        container.innerHTML = '';
        const { bots, modelCatalog, providerCatalog } = botConfigData;

        ['gateway', 'openclaw', 'bridge'].forEach(botKey => {
            const cfg = (bots && bots[botKey]) || {};
            const meta = BOT_META[botKey] || { name: botKey.toUpperCase(), role: '' };

            const card = document.createElement('div');
            card.className = 'bot-config-card';
            // Hermes (gateway) cust card gets the rosy overlay in its BODY
            // background (header stays clean) — opposite of the reply name-card.
            if (botKey === 'gateway') {
                card.classList.add('hermes-custcard');
                const bodyOverlay = document.createElement('div');
                bodyOverlay.className = 'hermes-custcard-overlay';
                bodyOverlay.setAttribute('aria-hidden', 'true');
                card.appendChild(bodyOverlay);
            }

            const head = document.createElement('div');
            head.className = 'bot-config-head';
            head.innerHTML = `<span class="bot-config-name">${escapeHtml(meta.name)}</span><span class="bot-config-role">${escapeHtml(meta.role)}</span>`;
            card.appendChild(head);

            // --- Identity row: avatar + display name (messaging-app style) ---
            const idRow = document.createElement('div');
            idRow.className = 'bot-config-identity';

            const avatarBox = document.createElement('div');
            avatarBox.className = 'bot-avatar bot-avatar-lg';
            renderAvatarInto(avatarBox, botKey, cfg);

            const idFields = document.createElement('div');
            idFields.className = 'bot-config-id-fields';
            const nameLabel = document.createElement('label');
            nameLabel.className = 'bot-config-field-label';
            nameLabel.textContent = 'DISPLAY NAME';
            const nameInput = document.createElement('input');
            nameInput.type = 'text';
            nameInput.className = 'settings-input';
            nameInput.maxLength = 48;
            nameInput.placeholder = cfg.defaultName || meta.name;
            nameInput.value = cfg.displayName || '';

            const pfpBtn = document.createElement('button');
            pfpBtn.type = 'button';
            pfpBtn.className = 'zine-action-pill bot-pfp-btn';
            pfpBtn.textContent = cfg.pfpUrl ? 'CHANGE PHOTO' : 'UPLOAD PHOTO';
            const pfpInput = document.createElement('input');
            pfpInput.type = 'file';
            pfpInput.accept = 'image/png,image/jpeg,image/gif,image/webp';
            pfpInput.hidden = true;
            pfpBtn.addEventListener('click', () => pfpInput.click());
            pfpInput.addEventListener('change', () => {
                if (pfpInput.files && pfpInput.files[0]) uploadBotAvatar(botKey, pfpInput.files[0], pfpBtn, avatarBox);
            });

            idFields.appendChild(nameLabel);
            idFields.appendChild(nameInput);
            idFields.appendChild(pfpBtn);
            idFields.appendChild(pfpInput);
            idRow.appendChild(avatarBox);
            idRow.appendChild(idFields);
            card.appendChild(idRow);

            // Model selector row
            const modelRow = document.createElement('div');
            modelRow.className = 'bot-config-row';
            const modelLabel = document.createElement('label');
            modelLabel.className = 'bot-config-field-label';
            modelLabel.textContent = 'ACTIVE MODEL';
            const modelSelect = buildSelectFromCatalog(modelCatalog[botKey] || [], cfg.model || '', true);
            
            const modelInput = document.createElement('input');
            modelInput.type = 'text';
            modelInput.className = 'settings-input';
            modelInput.placeholder = 'e.g. qwen2.5-coder or deepseek/deepseek-chat';
            modelInput.value = cfg.model || '';
            modelInput.style.display = 'none';

            modelRow.appendChild(modelLabel);
            if (botKey === 'gateway') {
                // Hermes (gateway) model is managed by the dedicated, live-
                // validated "Hermes Model" picker — not this legacy dropdown.
                // Point there instead of showing a non-functional "— DEFAULT —".
                const note = document.createElement('div');
                note.style.cssText = 'font-family:var(--font-mono); font-size:11px; opacity:0.8;';
                note.innerHTML = 'Hermes’s model is switched in the <strong>Hermes Model</strong> settings tab (live provider/key validation, full model lists).';
                const goBtn = document.createElement('button');
                goBtn.type = 'button';
                goBtn.className = 'settings-input';
                goBtn.style.cssText = 'cursor:pointer; margin-top:6px; width:fit-content;';
                goBtn.textContent = 'Open Hermes Model picker →';
                goBtn.addEventListener('click', () => {
                    if (window.innerWidth < 1024) {
                        setMobileView('diag');
                    } else {
                        const container = document.querySelector('.app-container');
                        if (container) container.classList.remove('ops-collapsed');
                        if (elements.opsPanel) elements.opsPanel.classList.remove('collapsed');
                    }
                    const sec = document.getElementById('section-hermes-model');
                    if (sec) {
                        toggleCollapsibleSection(sec, true);
                        setTimeout(() => {
                            sec.scrollIntoView({ behavior: 'smooth' });
                        }, 100);
                    }
                });
                modelRow.appendChild(note);
                modelRow.appendChild(goBtn);
            } else {
                modelRow.appendChild(modelSelect);
            }
            if (botKey === 'openclaw') {
                modelRow.appendChild(modelInput);
            }
            card.appendChild(modelRow);

            let providerSelect = null, apiKeyInput = null, baseUrlInput = null, clearKeyBox = null;

            // OpenClaw exposes the direct-inference provider + credentials.
            if (botKey === 'openclaw') {
                const provRow = document.createElement('div');
                provRow.className = 'bot-config-row';
                const provLabel = document.createElement('label');
                provLabel.className = 'bot-config-field-label';
                provLabel.textContent = 'PROVIDER PRESET';
                providerSelect = buildSelectFromCatalog(providerCatalog || [], cfg.provider || '', true);
                provRow.appendChild(provLabel);
                provRow.appendChild(providerSelect);
                card.appendChild(provRow);

                const keyRow = document.createElement('div');
                keyRow.className = 'bot-config-row bot-config-col';
                const keyLabel = document.createElement('label');
                keyLabel.className = 'bot-config-field-label';
                keyLabel.textContent = cfg.hasApiKey ? `API KEY (STORED: ${cfg.apiKeyMasked})` : 'API KEY';
                apiKeyInput = document.createElement('input');
                apiKeyInput.type = 'password';
                apiKeyInput.className = 'settings-input';
                apiKeyInput.placeholder = cfg.hasApiKey ? 'Leave blank to keep current key' : 'Paste provider API key…';
                apiKeyInput.autocomplete = 'off';
                keyRow.appendChild(keyLabel);
                keyRow.appendChild(apiKeyInput);
                if (cfg.hasApiKey) {
                    const clearWrap = document.createElement('label');
                    clearWrap.className = 'bot-config-clear';
                    clearKeyBox = document.createElement('input');
                    clearKeyBox.type = 'checkbox';
                    clearWrap.appendChild(clearKeyBox);
                    clearWrap.appendChild(document.createTextNode(' Clear stored key'));
                    keyRow.appendChild(clearWrap);
                }
                card.appendChild(keyRow);

                const urlRow = document.createElement('div');
                urlRow.className = 'bot-config-row bot-config-col';
                const urlLabel = document.createElement('label');
                urlLabel.className = 'bot-config-field-label';
                urlLabel.textContent = 'BASE URL OVERRIDE (OPTIONAL)';
                baseUrlInput = document.createElement('input');
                baseUrlInput.type = 'text';
                baseUrlInput.className = 'settings-input';
                baseUrlInput.placeholder = 'https://api.cerebras.ai/v1';
                baseUrlInput.value = cfg.baseUrl || '';
                urlRow.appendChild(urlLabel);
                urlRow.appendChild(baseUrlInput);
                card.appendChild(urlRow);
            }

            const actionsRow = document.createElement('div');
            actionsRow.className = 'bot-config-actions';
            actionsRow.style.display = 'flex';
            actionsRow.style.gap = '8px';
            actionsRow.style.marginTop = '12px';

            const saveBtn = document.createElement('button');
            saveBtn.className = 'zine-action-pill bot-config-save';
            saveBtn.textContent = 'SAVE CONFIG';
            saveBtn.addEventListener('click', () => {
                const isCustom = botKey === 'openclaw' && providerSelect && providerSelect.value === 'custom';
                const modelVal = isCustom ? modelInput.value.trim() : modelSelect.value;
                const payload = { bot: botKey, model: modelVal, displayName: nameInput.value.trim() };
                if (botKey === 'openclaw') {
                    payload.provider = providerSelect ? providerSelect.value : '';
                    payload.baseUrl = baseUrlInput ? baseUrlInput.value.trim() : '';
                    if (clearKeyBox && clearKeyBox.checked) {
                        payload.clearKey = true;
                    } else if (apiKeyInput && apiKeyInput.value.trim()) {
                        payload.apiKey = apiKeyInput.value.trim();
                    }
                }
                saveBtn.disabled = true;
                saveBtn.textContent = 'SAVING…';
                fetch('/api/botconfig', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
                    .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); } return res.json().then(d => ({ ok: res.ok, d })); })
                    .then(({ ok, d }) => {
                        if (!ok) throw new Error(d.error || 'Save failed');
                        botConfigData = d;
                        showNotification(`${meta.name} config saved`);
                        renderBotConfigEditor();
                    })
                    .catch(err => { showNotification(`Error: ${err.message}`); saveBtn.disabled = false; saveBtn.textContent = 'SAVE CONFIG'; });
            });
            actionsRow.appendChild(saveBtn);

            let testBtn = null;
            let consoleBox = null;

            if (botKey === 'openclaw') {
                testBtn = document.createElement('button');
                testBtn.type = 'button';
                testBtn.className = 'zine-action-pill';
                testBtn.style.backgroundColor = '#7b85b0'; // Periwinkle
                testBtn.style.color = '#1a1a18';
                testBtn.textContent = 'TEST CONNECTION';
                
                consoleBox = document.createElement('div');
                consoleBox.className = 'zine-console-box';
                consoleBox.style.marginTop = '10px';
                consoleBox.style.padding = '8px';
                consoleBox.style.fontFamily = 'var(--font-mono)';
                consoleBox.style.fontSize = '10px';
                consoleBox.style.border = '1px dashed var(--border-color, #1a1a18)';
                consoleBox.style.backgroundColor = 'rgba(0,0,0,0.03)';
                consoleBox.style.display = 'none';

                testBtn.addEventListener('click', () => {
                    const isCustom = providerSelect.value === 'custom';
                    const payload = {
                        bot: botKey,
                        provider: providerSelect.value,
                        model: isCustom ? modelInput.value.trim() : modelSelect.value,
                        baseUrl: baseUrlInput ? baseUrlInput.value.trim() : '',
                        apiKey: apiKeyInput ? apiKeyInput.value.trim() : ''
                    };

                    consoleBox.style.display = 'block';
                    consoleBox.style.color = 'inherit';
                    consoleBox.innerHTML = '<span style="opacity: 0.7;">Testing API connection...</span>';
                    testBtn.disabled = true;
                    testBtn.textContent = 'TESTING...';

                    fetch('/api/botconfig/test', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(payload)
                    })
                    .then(res => {
                        if (res.status === 401) {
                            window.location.href = '/login';
                            throw new Error('Not authenticated');
                        }
                        return res.json();
                    })
                    .then(data => {
                        testBtn.disabled = false;
                        testBtn.textContent = 'TEST CONNECTION';
                        if (data.ok) {
                            consoleBox.style.color = 'var(--olive-green, #7a8c5e)';
                            consoleBox.innerHTML = `<strong>✅ SUCCESS:</strong> ${escapeHtml(data.message)}`;
                        } else {
                            consoleBox.style.color = 'var(--accent-red, #c97b8a)';
                            consoleBox.innerHTML = `<strong>❌ ERROR:</strong> ${escapeHtml(data.error)}`;
                        }
                    })
                    .catch(err => {
                        testBtn.disabled = false;
                        testBtn.textContent = 'TEST CONNECTION';
                        consoleBox.style.color = 'var(--accent-red, #c97b8a)';
                        consoleBox.innerHTML = `<strong>❌ EXCEPTION:</strong> ${escapeHtml(err.message)}`;
                    });
                });

                actionsRow.appendChild(testBtn);
            }

            card.appendChild(actionsRow);
            if (consoleBox) {
                card.appendChild(consoleBox);
            }

            container.appendChild(card);
            // Upgrade this card's native selects into zine dropdowns.
            mountZineDropdowns(card);

            // OpenClaw: toggle custom model text input visibility based on provider
            if (botKey === 'openclaw' && providerSelect) {
                const updateModelFieldVisibility = () => {
                    const isCustom = providerSelect.value === 'custom';
                    const modelSelectWrap = modelSelect.closest('.zine-dropdown') || modelSelect;
                    if (isCustom) {
                        modelSelectWrap.style.display = 'none';
                        modelInput.style.display = 'block';
                    } else {
                        modelSelectWrap.style.display = 'block';
                        modelInput.style.display = 'none';
                    }
                };
                providerSelect.addEventListener('change', updateModelFieldVisibility);
                updateModelFieldVisibility();
            }
        });
    }



    // fetchServicesStatus / renderServicesStatus removed in v1.7.0.
    // The [SERVICES_STATUS] sidebar panel is gone; backend endpoint kept intact.
    let servicesPollInterval = null;

    function startServicesPolling() {
        // Only pending-skills poll remains; services status panel removed.
        fetchPendingSkills();
        if (servicesPollInterval) clearInterval(servicesPollInterval);
        servicesPollInterval = setInterval(() => { fetchPendingSkills(); }, 10000);
    }

    // ── Owner consent gate: skills the agent learned, awaiting one-tap approval ──
    function fetchPendingSkills() {
        fetch('/api/skills/pending')
            .then(res => { if (res.status === 401) { window.location.href = '/login'; throw new Error('auth'); } return res.json(); })
            .then(renderPendingSkills)
            .catch(err => console.debug('pending skills fetch failed:', err));
    }

    function renderPendingSkills(data) {
        const section = document.getElementById('pending-skills-section');
        const list = document.getElementById('pending-skills-list');
        if (!section || !list) return;
        const items = (data && data.pending) || [];
        if (items.length === 0) { section.style.display = 'none'; list.innerHTML = ''; return; }
        section.style.display = 'block';
        list.innerHTML = '';
        items.forEach(s => {
            const li = document.createElement('li');
            li.className = 'pending-skill-row';
            const info = document.createElement('div');
            info.className = 'pending-skill-info';
            info.innerHTML = `<span class="pending-skill-name">${escapeHtml(s.name)}</span>` +
                (s.description ? `<span class="pending-skill-desc">${escapeHtml(s.description)}</span>` : '');
            const actions = document.createElement('div');
            actions.className = 'pending-skill-actions';
            const ok = document.createElement('button');
            ok.className = 'zine-action-pill pending-approve'; ok.textContent = '✓ KEEP';
            ok.onclick = () => decidePendingSkill(s.path, 'approve');
            const no = document.createElement('button');
            no.className = 'zine-action-pill pending-reject'; no.textContent = '✕ DROP';
            no.onclick = () => decidePendingSkill(s.path, 'reject');
            actions.appendChild(ok); actions.appendChild(no);
            li.appendChild(info); li.appendChild(actions);
            list.appendChild(li);
        });
    }

    function decidePendingSkill(path, decision) {
        fetch('/api/skills/pending', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: path, decision: decision }),
        }).then(res => res.json()).then(r => {
            showExplorerToast(r.ok ? (decision === 'approve' ? '✓ SKILL KEPT' : '✕ SKILL DROPPED') : '⚠ FAILED', r.message || r.error || '', !r.ok);
            fetchPendingSkills();  // refresh the list immediately
        }).catch(() => showExplorerToast('⚠ FAILED', 'Could not reach server', true));
    }

    // Bus log features discarded.



    let toastTimeout = null;
    function showNotification(msg) {
        let toast = document.getElementById('retro-neon-toast');
        if (!toast) { 
            toast = document.createElement('div'); 
            toast.id = 'retro-neon-toast'; 
            document.body.appendChild(toast); 
            toast.addEventListener('click', () => toast.classList.add('hidden'));
        }
        toast.textContent = msg;
        toast.classList.remove('hidden');
        if (toastTimeout) clearTimeout(toastTimeout);
        toastTimeout = setTimeout(() => toast.classList.add('hidden'), 1500);
    }

    function updateDiagnosticsPanel() {
        const providerElem = document.getElementById('diag-provider');
        if (providerElem) providerElem.textContent = 'HERMES';
        const logContainer = document.getElementById('diag-console-logs');
        if (logContainer) {
            const convo = conversations[activeConversationId];
            logContainer.innerHTML = (convo?.logs || []).map(l => `<div class="console-entry">&gt; ${escapeHtml(l)}</div>`).join('');
            logContainer.scrollTop = logContainer.scrollHeight;
        }
    }



    // Automation viewer: shows the latest captured browser frame.
    function renderBrowserFrame(data) {
        const img = document.getElementById('automation-viewer-img');
        const empty = document.getElementById('automation-viewer-empty');
        if (img && data.dataUrl) {
            img.src = data.dataUrl;
            img.style.display = 'block';
            if (empty) empty.style.display = 'none';
        }
        const provider = (data.provider || '').toString().toUpperCase();
        const ts = data.ts ? new Date(data.ts * 1000).toLocaleTimeString() : new Date().toLocaleTimeString();
        setAutomationViewerStatus(`${provider || 'FRAME'} @ ${ts}${data.url ? ` — ${data.url}` : ''}`, false);
    }

    function setAutomationViewerStatus(text, isError) {
        const status = document.getElementById('automation-viewer-status');
        if (!status) return;
        status.textContent = text;
        status.classList.toggle('viewer-status-error', !!isError);
    }

    function requestBrowserCapture() {
        if (!socket || socket.readyState !== WebSocket.OPEN) {
            setAutomationViewerStatus('WebSocket disconnected.', true);
            return;
        }
        // A live screencast already paints the viewport; a one-off capture would
        // just fight it for the status line. No-op while streaming.
        if (screencastActive) {
            setAutomationViewerStatus('Stream is live — stop it to capture a still.', false);
            return;
        }
        setAutomationViewerStatus('Capturing frame…', false);
        socket.send(JSON.stringify({ type: 'capture_browser' }));
    }

    // ── Live CDP screencast (Issue F) ───────────────────────────────────────
    let screencastActive = false;
    let screencastFollowing = false;
    let screencastFrameCount = 0;

    // A continuous JPEG frame from Page.startScreencast — render it into the
    // same viewport <img> the on-demand capture uses.
    function renderScreencastFrame(data) {
        const img = document.getElementById('automation-viewer-img');
        const empty = document.getElementById('automation-viewer-empty');
        if (img && data.data) {
            img.src = data.data;
            img.style.display = 'block';
            if (empty) empty.style.display = 'none';
        }
        screencastFrameCount++;
        // Throttle the status text update so we don't thrash the DOM per frame.
        if (screencastFrameCount % 5 === 1) {
            const provider = (data.provider || 'LIVE').toString().toUpperCase();
            const tag = screencastFollowing ? '⟳ ' : '';  // follow-mode marker
            setAutomationViewerStatus(`● ${tag}${provider}`, false);
        }
    }

    function setScreencastActive(active, provider, following) {
        screencastActive = !!active;
        if (typeof following === 'boolean') screencastFollowing = following;
        if (active) screencastFrameCount = 0;
        const btn = document.getElementById('screencast-toggle-btn');
        if (btn) {
            btn.textContent = active ? '⏹ STOP STREAM' : '▶ LIVE STREAM';
            btn.classList.toggle('streaming', active);
        }
        // Mark the viewer steerable (crosshair cursor) only while streaming.
        const viewer = document.querySelector('.automation-viewer');
        if (viewer) viewer.classList.toggle('steerable', !!active);
        if (active) {
            const tag = screencastFollowing ? '⟳ FOLLOWING ' : 'LIVE ';
            setAutomationViewerStatus(`● ${tag}${(provider || '').toString().toUpperCase()}`, false);
        } else {
            screencastFollowing = false;
            setAutomationViewerStatus('STREAM STOPPED', false);
        }
    }

    // Reconcile the toggle with the server's authoritative status on (re)connect.
    function applyScreencastStatus(status) {
        if (!status) return;
        setScreencastActive(!!status.active, status.provider, !!status.following);
        if (status.active && typeof status.frames === 'number') {
            screencastFrameCount = status.frames;
        }
    }

    function toggleScreencast() {
        if (!socket || socket.readyState !== WebSocket.OPEN) {
            setAutomationViewerStatus('WebSocket disconnected.', true);
            return;
        }
        if (screencastActive) {
            socket.send(JSON.stringify({ type: 'stop_screencast' }));
            setAutomationViewerStatus('Stopping stream…', false);
        } else {
            socket.send(JSON.stringify({ type: 'start_screencast' }));
            setAutomationViewerStatus('Starting live stream…', false);
        }
    }

    // ── Human-in-the-loop steering (Task 3) ─────────────────────────────────
    // Translate a click on the screencast <img> into a normalized (x_ratio,
    // y_ratio) on the underlying page, accounting for object-fit:contain
    // letterboxing, then send it for injection into the live Playwright page.
    function handleViewerClick(evt) {
        const img = document.getElementById('automation-viewer-img');
        if (!img) return;
        // Only steer while a live stream is painting the viewport; a stale still
        // frame doesn't correspond to the current page state.
        if (!screencastActive) {
            setAutomationViewerStatus('Start the live stream to steer.', false);
            return;
        }
        if (!socket || socket.readyState !== WebSocket.OPEN) {
            setAutomationViewerStatus('WebSocket disconnected.', true);
            return;
        }
        const natW = img.naturalWidth, natH = img.naturalHeight;
        if (!natW || !natH) return;  // image not yet loaded

        const rect = img.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;

        // object-fit: contain — the bitmap is scaled uniformly to fit inside the
        // layout box, leaving letterbox (top/bottom) or pillarbox (left/right)
        // padding. Recover the rendered image rect inside the element box.
        const scale = Math.min(rect.width / natW, rect.height / natH);
        const renderedW = natW * scale;
        const renderedH = natH * scale;
        const padX = (rect.width - renderedW) / 2;
        const padY = (rect.height - renderedH) / 2;

        const localX = evt.clientX - rect.left - padX;
        const localY = evt.clientY - rect.top - padY;

        // Discard clicks that land in the letterbox/pillarbox padding.
        if (localX < 0 || localY < 0 || localX > renderedW || localY > renderedH) {
            setAutomationViewerStatus('Click landed outside the page frame.', false);
            return;
        }

        const xRatio = Math.min(Math.max(localX / renderedW, 0), 1);
        const yRatio = Math.min(Math.max(localY / renderedH, 0), 1);

        socket.send(JSON.stringify({
            type: 'user_action',
            action: 'click',
            x_ratio: xRatio,
            y_ratio: yRatio,
        }));
        setAutomationViewerStatus(
            `↳ CLICK ${(xRatio * 100).toFixed(1)}% / ${(yRatio * 100).toFixed(1)}%`, false);

        // Brief visual ping at the click location for feedback.
        showViewerClickPing(evt.clientX - rect.left, evt.clientY - rect.top);
    }

    // Transient ring where the user clicked, anchored inside the viewer frame.
    function showViewerClickPing(x, y) {
        const frame = document.querySelector('.automation-viewer-frame');
        if (!frame) return;
        const ping = document.createElement('span');
        ping.className = 'viewer-click-ping';
        ping.style.left = `${x}px`;
        ping.style.top = `${y}px`;
        frame.appendChild(ping);
        // Self-remove after the CSS animation; guard if the node already left.
        setTimeout(() => { if (ping.parentNode) ping.parentNode.removeChild(ping); }, 600);
    }

    function handleUserActionResult(data) {
        if (data.ok) {
            const tag = (data.provider || '').toString().toUpperCase();
            setAutomationViewerStatus(
                `✓ CLICK @ ${data.x}, ${data.y}${tag ? ` · ${tag}` : ''}`, false);
        } else {
            setAutomationViewerStatus(data.message || 'Click failed.', true);
        }
    }

    // Action triggers: restart a bot / capture a frame.
    function triggerBotRestart(bot) {
        if (!socket || socket.readyState !== WebSocket.OPEN) {
            showExplorerToast('⚠ WEBSOCKET DISCONNECTED', `Cannot restart ${bot}`, true);
            return;
        }
        showExplorerToast(`♻ RESTART // ${bot.toUpperCase()}`, 'Restart command sent…');
        socket.send(JSON.stringify({ type: 'restart_bot', bot }));
    }

    function handleActionResult(data) {
        const ok = !!data.ok;
        const label = (data.bot || data.action || 'ACTION').toUpperCase();
        showExplorerToast(`${ok ? '✓' : '⚠'} ${label}`, data.message || (ok ? 'Done.' : 'Failed.'), !ok);
    }

    function initBotNetworkControls() {
        const capBtn = document.getElementById('automation-capture-btn');
        if (capBtn) capBtn.addEventListener('click', requestBrowserCapture);
        const streamBtn = document.getElementById('screencast-toggle-btn');
        if (streamBtn) streamBtn.addEventListener('click', toggleScreencast);
        // Human-in-the-loop steering (Task 3): clicks on the live frame inject
        // into the mirrored Playwright page.
        const viewerImg = document.getElementById('automation-viewer-img');
        if (viewerImg) viewerImg.addEventListener('click', handleViewerClick);
    }

    // Fullscreen toggle: adds body.fullscreen-layout to hide the navbar banner
    // and mobile tab bar, giving the chat 100% viewport. A floating restore
    // button appears in the top-right corner to exit fullscreen mode.
    // Preference is persisted in localStorage so it survives hard-refresh.
    function initFullscreen() {
        const FS_KEY = 'webui_fullscreen';

        // Inject the floating restore button once into <body>
        const restoreBtn = document.createElement('button');
        restoreBtn.className = 'fullscreen-restore-btn';
        restoreBtn.id = 'fullscreen-restore-btn';
        restoreBtn.textContent = '× EXIT FULLSCREEN';
        restoreBtn.setAttribute('aria-label', 'Exit fullscreen');
        document.body.appendChild(restoreBtn);

        function enterFullscreen() {
            document.body.classList.add('fullscreen-layout');
            localStorage.setItem(FS_KEY, '1');
        }
        function exitFullscreen() {
            document.body.classList.remove('fullscreen-layout');
            localStorage.removeItem(FS_KEY);
        }

        // Restore persisted preference on load
        if (localStorage.getItem(FS_KEY) === '1') enterFullscreen();

        // Navbar fullscreen button (the ⛶ icon added in index.html)
        const fsBtn = document.getElementById('fullscreen-btn');
        if (fsBtn) {
            fsBtn.addEventListener('click', () => {
                if (document.body.classList.contains('fullscreen-layout')) {
                    exitFullscreen();
                } else {
                    enterFullscreen();
                }
            });
        }

        // Floating restore button exits fullscreen
        restoreBtn.addEventListener('click', exitFullscreen);
    }

    function setMobileView(view) {
        document.body.className = document.body.className.replace(/mobile-view-\w+/g, '') + ` mobile-view-${view}`;
        // Keep the saffron highlight on the tab matching the visible view
        document.querySelectorAll('.mobile-tab').forEach(tab => {
            tab.classList.toggle('active', tab.getAttribute('data-view') === view);
        });
        if (view === 'diag') { loadBotConfig(); }

    }

    // Safely shorten an id for a label, tolerating null/undefined/non-string ids
    // so a malformed event can never throw and blank the whole watch panel.
    function _shortId(id, sep) {
        if (id == null) return '?';
        const s = String(id);
        const parts = s.split(sep);
        return parts[parts.length - 1] || s;
    }

    function handleAgentEvent(ev) {
        if (!ev || !ev.kind) return;
        const sessionId = ev.session_id || 'unknown';
        
        if (!observedSessions[sessionId]) {
            observedSessions[sessionId] = {
                id: sessionId,
                kind: 'session',
                label: `Session ${_shortId(sessionId, '_')}`,
                startTime: ev.ts * 1000,
                endTime: null,
                status: 'running',
                platform: ev.platform || 'unknown',
                children: [],
                childrenMap: {},
                expanded: true
            };
        }
        
        const sess = observedSessions[sessionId];
        
        if (ev.kind === 'session.start') {
            sess.startTime = ev.ts * 1000;
            sess.platform = ev.platform || sess.platform;
            sess.status = 'running';
            renderTree();
        } else if (ev.kind === 'session.end') {
            sess.endTime = ev.ts * 1000;
            sess.status = ev.status || 'done';
            if (sess.timerInterval) {
                clearInterval(sess.timerInterval);
                sess.timerInterval = null;
            }
            renderTree();
        } else if (ev.kind === 'turn.start') {
            const turnId = ev.turn_id || `turn-${Object.keys(sess.childrenMap).length + 1}`;
            const turnNode = {
                id: turnId,
                kind: 'turn',
                label: `Turn ${_shortId(turnId, ':')}`,
                startTime: ev.ts * 1000,
                endTime: null,
                status: 'running',
                children: [],
                childrenMap: {},
                expanded: true
            };
            sess.children.push(turnNode);
            sess.childrenMap[turnId] = turnNode;
            renderTree();
        } else if (ev.kind === 'turn.end') {
            const turnId = ev.turn_id;
            const turnNode = sess.childrenMap[turnId];
            if (turnNode) {
                turnNode.endTime = ev.ts * 1000;
                turnNode.status = 'done';
            }
            renderTree();
        } else if (ev.kind === 'api.start') {
            const apiId = ev.api_request_id;
            const turnId = ev.turn_id;
            const apiNode = {
                id: apiId,
                kind: 'api',
                label: `API: ${ev.provider} (${ev.model})`,
                startTime: ev.ts * 1000,
                endTime: null,
                status: 'running',
                details: `Provider: ${ev.provider}\nModel: ${ev.model}`,
                expanded: false
            };
            const parentNode = sess.childrenMap[turnId] || sess;
            parentNode.children.push(apiNode);
            sess.childrenMap[apiId] = apiNode;
            renderTree();
        } else if (ev.kind === 'api.end') {
            const apiId = ev.api_request_id;
            const apiNode = sess.childrenMap[apiId];
            if (apiNode) {
                apiNode.endTime = ev.ts * 1000;
                apiNode.status = 'done';
                if (ev.tokens) {
                    apiNode.details += `\nTokens: ${JSON.stringify(ev.tokens, null, 2)}`;
                }
                if (ev.duration) {
                    apiNode.details += `\nDuration: ${ev.duration.toFixed(2)}s`;
                }
            }
            renderTree();
        } else if (ev.kind === 'api.error') {
            const apiId = ev.api_request_id;
            const apiNode = sess.childrenMap[apiId];
            if (apiNode) {
                apiNode.endTime = ev.ts * 1000;
                apiNode.status = 'error';
                apiNode.details += `\nError: ${ev.error}`;
            }
            renderTree();
        } else if (ev.kind === 'tool.start') {
            const turnId = ev.turn_id;
            const toolName = ev.tool_name;
            const toolKey = `${toolName}_${turnId}`;
            const toolNode = {
                id: toolKey,
                kind: 'tool',
                label: `Tool: ${toolName}`,
                startTime: ev.ts * 1000,
                endTime: null,
                status: 'running',
                details: `Arguments: ${ev.args}`,
                expanded: false
            };
            const parentNode = sess.childrenMap[turnId] || sess;
            parentNode.children.push(toolNode);
            sess.childrenMap[toolKey] = toolNode;
            renderTree();
        } else if (ev.kind === 'tool.end') {
            const turnId = ev.turn_id;
            const toolName = ev.tool_name;
            const toolKey = `${toolName}_${turnId}`;
            const toolNode = sess.childrenMap[toolKey];
            if (toolNode) {
                toolNode.endTime = ev.ts * 1000;
                toolNode.status = ev.is_error ? 'error' : 'done';
                toolNode.details += `\nResult: ${ev.result}`;
            }
            renderTree();
        } else if (ev.kind === 'subagent.start') {
            const childId = ev.child_session_id;
            const parentId = ev.parent_session_id;
            if (!observedSessions[childId]) {
                observedSessions[childId] = {
                    id: childId,
                    parentId: parentId,
                    kind: 'subagent',
                    label: `Subagent: ${_shortId(childId, '_')}`,
                    startTime: ev.ts * 1000,
                    endTime: null,
                    status: 'running',
                    goal: ev.goal || '',
                    children: [],
                    childrenMap: {},
                    expanded: true
                };
            }
            const parentSess = observedSessions[parentId];
            if (parentSess) {
                parentSess.children.push(observedSessions[childId]);
                parentSess.childrenMap[childId] = observedSessions[childId];
            }
            renderTree();
        } else if (ev.kind === 'subagent.stop') {
            const childId = ev.child_session_id;
            const subSess = observedSessions[childId];
            if (subSess) {
                subSess.endTime = ev.ts * 1000;
                subSess.status = ev.status || 'done';
                subSess.details = `Summary: ${ev.summary}`;
            }
            renderTree();
        } else if (ev.kind.startsWith('health.')) {
            updateCapabilityHealth(ev.capability, ev.ok, ev.diagnostic);
        } else if (ev.kind.startsWith('gate.') || ev.kind.startsWith('checkpoint.') || ev.kind.startsWith('rollback.')) {
            updateGeneralHealth(ev);
        }
    }

    function renderTree() {
        const container = document.getElementById('watch-execution-tree');
        if (!container) return;
        
        const rootSessions = Object.values(observedSessions).filter(s => !s.parentId);
        
        if (rootSessions.length === 0) {
            container.innerHTML = '<div class="watch-empty-state">No execution events captured yet. Run a Hermes turn to see live observability logs.</div>';
            return;
        }
        
        container.innerHTML = '';
        rootSessions.forEach(root => {
            container.appendChild(createTreeNodeDOM(root));
        });
    }

    function createTreeNodeDOM(node) {
        const nodeDiv = document.createElement('div');
        nodeDiv.className = `tree-node tree-${node.kind}-node`;
        if (node.expanded) nodeDiv.classList.add('expanded');
        
        let elapsedStr = '';
        const now = Date.now();
        const start = node.startTime;
        const end = node.endTime;
        
        if (start) {
            if (end) {
                elapsedStr = ((end - start) / 1000).toFixed(1) + 's';
            } else {
                elapsedStr = ((now - start) / 1000).toFixed(1) + 's';
                if (!node.timerInterval) {
                    node.timerInterval = setInterval(() => {
                        const timerSpan = nodeDiv.querySelector('.tree-node-duration');
                        if (timerSpan) {
                            const curElapsed = ((Date.now() - node.startTime) / 1000).toFixed(1) + 's';
                            timerSpan.textContent = curElapsed;
                        }
                    }, 200);
                }
            }
        }
        
        if (end && node.timerInterval) {
            clearInterval(node.timerInterval);
            node.timerInterval = null;
        }
        
        const headerDiv = document.createElement('div');
        headerDiv.className = 'tree-node-header';
        
        const leftSpan = document.createElement('span');
        leftSpan.className = 'tree-node-left';
        
        const titleSpan = document.createElement('span');
        titleSpan.className = 'tree-node-title';
        titleSpan.textContent = node.label || `${node.kind.toUpperCase()}: ${node.id.split('_').slice(-1)[0]}`;
        leftSpan.appendChild(titleSpan);
        
        if (elapsedStr) {
            const durationSpan = document.createElement('span');
            durationSpan.className = 'tree-node-duration';
            durationSpan.textContent = elapsedStr;
            leftSpan.appendChild(durationSpan);
        }
        
        headerDiv.appendChild(leftSpan);
        
        const statusSpan = document.createElement('span');
        statusSpan.className = `tree-node-status ${node.status}`;
        statusSpan.textContent = node.status;
        headerDiv.appendChild(statusSpan);
        
        nodeDiv.appendChild(headerDiv);
        
        headerDiv.addEventListener('click', (e) => {
            node.expanded = !node.expanded;
            nodeDiv.classList.toggle('expanded', node.expanded);
            e.stopPropagation();
        });
        
        let detailsText = '';
        if (node.kind === 'subagent') {
            detailsText = `Goal: ${node.goal}`;
            if (node.details) detailsText += `\n${node.details}`;
        } else if (node.details) {
            detailsText = node.details;
        }
        
        if (detailsText) {
            const detailsDiv = document.createElement('div');
            detailsDiv.className = 'tree-node-details';
            detailsDiv.textContent = detailsText;
            nodeDiv.appendChild(detailsDiv);
        }
        
        if (node.children && node.children.length > 0) {
            const childrenContainer = document.createElement('div');
            childrenContainer.className = 'tree-node-children';
            node.children.forEach(child => {
                childrenContainer.appendChild(createTreeNodeDOM(child));
            });
            nodeDiv.appendChild(childrenContainer);
        }
        
        return nodeDiv;
    }

    function updateCapabilityHealth(capability, ok, diagnostic) {
        const row = document.querySelector(`.watch-health-table tr[data-capability="${capability}"]`);
        if (row) {
            const statusTd = row.children[1];
            const diagTd = row.children[2];
            if (statusTd) {
                statusTd.innerHTML = ok ? '<span class="neon-dot online"></span> READY' : '<span class="neon-dot" style="background-color: var(--dusty-rose);"></span> FAILED';
            }
            if (diagTd) {
                diagTd.textContent = diagnostic || (ok ? 'pass' : 'fail');
            }
        }
    }

    function updateGeneralHealth(ev) {
        const logContainer = document.getElementById('watch-health-log');
        if (!logContainer) return;
        
        if (logContainer.querySelector('div[style*="opacity"]')) {
            logContainer.innerHTML = '';
        }
        
        const entry = document.createElement('div');
        entry.style.marginBottom = '6px';
        entry.style.borderBottom = '1px dashed rgba(26, 26, 24, 0.1)';
        entry.style.paddingBottom = '4px';
        
        const tsStr = new Date(ev.ts * 1000).toLocaleTimeString();
        
        let text = '';
        if (ev.kind === 'gate.result') {
            const passStr = ev.pass ? 'PASS' : 'FAIL';
            text = `[${tsStr}] <strong>GATE RESULT: ${passStr}</strong> - ${ev.reason}`;
            entry.style.color = ev.pass ? 'var(--olive-green)' : 'var(--dusty-rose)';
        } else if (ev.kind === 'checkpoint.event') {
            text = `[${tsStr}] <strong>CHECKPOINT:</strong> ${ev.action} (restored to ${ev.restored_to || 'N/A'})`;
        } else if (ev.kind === 'rollback.event') {
            text = `[${tsStr}] <strong>ROLLBACK:</strong> reverted to ${ev.to}`;
            entry.style.color = 'var(--dusty-rose)';
        } else {
            text = `[${tsStr}] <strong>EVENT [${ev.kind}]:</strong> ${JSON.stringify(ev)}`;
        }
        
        entry.innerHTML = text;
        logContainer.appendChild(entry);
        logContainer.scrollTop = logContainer.scrollHeight;
    }

    function initClock() {
        const clockElem = document.getElementById('header-clock');
        if (clockElem) setInterval(() => clockElem.textContent = new Date().toTimeString().split(' ')[0], 1000);
    }

    function init() {
        applyTheme();
        applyAppName();
        mountZineDropdowns(document);
        syncGeneralSettingsFields();

        renderHistoryList();
        loadActiveConversation();
        initEvents();
        connectWebSocket();
        loadDirectory('');
        setMobileView('workspace');
        // Eager-load bot identities so chat-bubble names/pfps render immediately,
        // and populate the right-rail customization editor.
        loadBotConfig(false).then(() => { refreshChatAvatars(); renderBotConfigEditor(); });
        initBotNetworkControls();
        initFullscreen();
        startServicesPolling();
    }

    document.addEventListener('DOMContentLoaded', init);
})();
