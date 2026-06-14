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

    // Settings (persisted in localStorage)
    const defaultSettings = { lightTheme: false, researchModeDefault: true, providerPriority: '', injectContext: true, appDisplayName: 'RESEARCH_ASSISTANT' };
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
    // Tapping anywhere outside an agent bubble / its menu collapses open analysis.
    document.addEventListener('click', (e) => {
        if (e.target.closest('.thinking-container-wrapper')) return;
        if (e.target.closest('.message-options-popup')) return;
        if (e.target.closest('.message-bubble-agent')) return;
        closeAllAnalysis();
    });

    function showBubbleOptions(bubble, event, isUser = false) {
        closeActivePopup();

        const popup = document.createElement('div');
        popup.className = 'message-options-popup';
        
        if (isUser) {
            const copyBtn = document.createElement('button');
            copyBtn.className = 'message-options-item';
            copyBtn.textContent = '📋 Copy Prompt';
            copyBtn.addEventListener('click', () => {
                const textContentEl = bubble.querySelector('.message-text-content');
                const textToCopy = textContentEl ? textContentEl.textContent : bubble.textContent.trim();
                navigator.clipboard.writeText(textToCopy).then(() => {
                    showNotification('Prompt copied to clipboard');
                }).catch(err => {
                    console.error('Failed to copy text: ', err);
                });
                closeActivePopup();
            });
            popup.appendChild(copyBtn);
        } else {
            const thinkingContainer = bubble.querySelector('.thinking-container-wrapper');
            
            // Only offer "View Analysis" when this bot actually produced logs/steps.
            const hasAnalysis = thinkingContainer && thinkingContainer.querySelector('.thinking-analysis-panel');
            if (hasAnalysis) {
                const isOpen = thinkingContainer.classList.contains('analysis-open');
                const viewAnalysisBtn = document.createElement('button');
                viewAnalysisBtn.className = 'message-options-item';
                viewAnalysisBtn.textContent = isOpen ? '🙈 Hide Analysis' : '🔍 View Analysis';
                viewAnalysisBtn.addEventListener('click', () => {
                    if (!isOpen) {
                        closeAllAnalysis();
                        thinkingContainer.classList.add('analysis-open');
                    } else {
                        thinkingContainer.classList.remove('analysis-open');
                    }
                    closeActivePopup();
                });
                popup.appendChild(viewAnalysisBtn);
            }
            
            const copyBtn = document.createElement('button');
            copyBtn.className = 'message-options-item';
            copyBtn.textContent = '📋 Copy Response';
            copyBtn.addEventListener('click', () => {
                const answerContainer = bubble.querySelector('.answer-container');
                const textToCopy = answerContainer ? answerContainer.textContent : '';
                navigator.clipboard.writeText(textToCopy).then(() => {
                    showNotification('Response copied to clipboard');
                }).catch(err => {
                    console.error('Failed to copy text: ', err);
                });
                closeActivePopup();
            });
            popup.appendChild(copyBtn);
        }

        popup.style.left = `${event.pageX}px`;
        popup.style.top = `${event.pageY}px`;
        
        document.body.appendChild(popup);
        activePopup = popup;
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
        closeOpsBtn: document.getElementById('close-ops-btn'),
        opsPanel: document.getElementById('ops-panel'),
        historyList: document.getElementById('history-list'),
        sendBtn: document.getElementById('send-btn'),
        researchToggle: document.getElementById('research-toggle'),
        newChatBtn: document.getElementById('new-chat-btn'),
        attachBtn: document.getElementById('attach-btn'),
        fileInput: document.getElementById('file-input'),
        fileBadges: document.getElementById('file-badges'),
        chatPanel: document.getElementById('chat-panel'),
        settingsBtn: document.getElementById('settings-btn'),
        settingsOverlay: document.getElementById('settings-overlay'),
        closeSettingsBtn: document.getElementById('close-settings-btn'),
        settingTheme: document.getElementById('setting-theme'),
        settingResearchDefault: document.getElementById('setting-research-default'),
        settingProviderPriority: document.getElementById('setting-provider-priority'),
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
        const footerCount = document.getElementById('footer-convo-count');
        if (footerCount) {
            footerCount.textContent = `CONVERSATIONS: ${totalConvos} ITEMS ACTIVE`;
        }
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
                ${collapsibleHtml}
            </div>
        `;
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
            const dlBtn = document.createElement('a');
            dlBtn.className = 'file-card-download';
            dlBtn.textContent = 'Download';
            dlBtn.href = `/api/download?path=${encodeURIComponent(file.path)}`;
            dlBtn.setAttribute('download', file.name);
            card.appendChild(nameSpan);
            card.appendChild(dlBtn);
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

        let stepsHtml = '';
        const stepEntries = Object.entries(steps);
        if (stepEntries.length > 0) {
            stepsHtml = '<div class="thinking-steps" style="display:flex; flex-direction:column; gap:6px; margin-bottom:10px;">';
            stepEntries.forEach(([stepName, stepData]) => {
                const duration = stepData.duration ? stepData.duration.toFixed(1) : '0.0';
                stepsHtml += `
                    <div class="thinking-step-card ${stepData.status || ''}" id="inline-step-${stepName}" style="display:flex; justify-content:space-between; align-items:center; border: 1px dashed var(--border-color); padding: 4px 8px; font-family: var(--font-mono); font-size:10px;">
                        <div class="thinking-step-info">
                            <span class="thinking-step-emoji">${stepData.emoji || '⚙️'}</span>
                            <span class="thinking-step-name">${stepName}</span>
                        </div>
                        <span class="thinking-step-time">${duration}s</span>
                    </div>
                `;
            });
            stepsHtml += '</div>';
        }

        let logsHtml = '';
        if (logs && logs.length > 0) {
            const prefixLines = logs.map(line => {
                return `<div class="console-entry"><span class="console-prompt">&gt;</span><span>${escapeHtml(line)}</span></div>`;
            }).join('');
            logsHtml = `<div class="thinking-logs-console">${prefixLines}</div>`;
        } else {
            logsHtml = `<div class="thinking-logs-console"><div class="console-entry"><span class="console-prompt">&gt;</span><span>Console idle...</span></div></div>`;
        }

        // The whole analysis panel is hidden by default via CSS on
        // .thinking-container-wrapper. "View Analysis" toggles .analysis-open
        // to reveal it; the inner content is always laid out (no inline
        // Show/Hide buttons cluttering the answer bubble).
        return `
            <div class="thinking-analysis-panel">
                <div class="thinking-title-bar">
                    <span>${statusIcon} THINKING_LOGS::CONSOLE</span>
                    <span class="thinking-status-pill">${escapeHtml(statusText)}</span>
                </div>
                <div class="thinking-details">
                    ${stepsHtml}
                    ${logsHtml}
                </div>
            </div>
        `;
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
    function buildAuthorRow(bot) {
        const ident = getBotIdentity(bot);
        const row = document.createElement('div');
        row.className = 'message-author-row';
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
        const msgDiv = ensureAgentPlaceholder(bot);
        const thinkingDiv = msgDiv.querySelector('.thinking-container-wrapper');
        if (thinkingDiv) {
            // Re-rendering the inner HTML preserves the .analysis-open class on
            // the wrapper, so an opened panel stays open across log updates.
            thinkingDiv.innerHTML = renderThinkingHtml(steps, logs, status);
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

    function typewriteAnswerInPlaceholder(text, save = true, files = null, bot = null) {
        const msgDiv = ensureAgentPlaceholder(bot);
        const answerDiv = msgDiv.querySelector('.answer-container');
        if (!answerDiv) return;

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

        const timeEl = document.createElement('div');
        timeEl.className = 'message-timestamp';
        timeEl.textContent = timestamp ? new Date(timestamp).toLocaleTimeString() : new Date().toLocaleTimeString();
        contentDiv.appendChild(timeEl);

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
        socket.onopen = () => { updateStatus('online'); reconnectDelay = 1000; if (reconnectTimeout) { clearTimeout(reconnectTimeout); reconnectTimeout = null; } if (typeof fetchServicesStatus === 'function') fetchServicesStatus(); };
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
        else if (data.type === 'answer') { typewriteAnswerInPlaceholder(data.answer, true, data.files || null, data.bot || null); if (data.state) handleStateUpdate(data.state); }
        else if (data.type === 'error') { appendSystemMessage(`Error: ${data.message}`); if (data.state) handleStateUpdate(data.state); }
        // ── Bot Network Consolidation (Task 7) ──────────────────────────────
        else if (data.type === 'bot_console') appendBotConsoleLines(data.bot, data.lines || []);
        else if (data.type === 'consoles_snapshot') seedBotConsoles(data.consoles || {});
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
        if (Object.values(currentStepsData).some(data => data.status === 'active')) startStepTimer();
        else stopStepTimer();
    }

    function applyUIStepState(step) {
        lastStateStep = step;
        const isRunning = step === 'starting' || step === 'running';
        if (elements.chatInput) elements.chatInput.disabled = isRunning;
        if (elements.researchToggle) elements.researchToggle.disabled = isRunning;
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
        initSettingsTabs();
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
                const researchMode = elements.researchToggle ? elements.researchToggle.checked : true;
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
        if (elements.newChatBtn) elements.newChatBtn.addEventListener('click', () => { selectConversation(null); if (window.innerWidth < 1024) setMobileView('workspace'); });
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
                const container = document.querySelector('.app-container');
                if (container) container.classList.toggle('ops-collapsed');
            });
        }
        if (elements.closeOpsBtn) {
            elements.closeOpsBtn.addEventListener('click', () => {
                if (window.innerWidth < 1024) {
                    setMobileView('workspace');
                } else {
                    const container = document.querySelector('.app-container');
                    if (container) container.classList.add('ops-collapsed');
                }
            });
        }
        function closeSettings(triggeredByPopstate = false) {
            if (elements.settingsOverlay && !elements.settingsOverlay.classList.contains('hidden')) {
                elements.settingsOverlay.classList.add('hidden');
                if (botNetworkInterval) { clearInterval(botNetworkInterval); botNetworkInterval = null; }
                if (!triggeredByPopstate && history.state && history.state.settingsOpen) {
                    history.back();
                }
            }
        }

        window.addEventListener('popstate', (e) => {
            const settingsOpen = elements.settingsOverlay && !elements.settingsOverlay.classList.contains('hidden');
            if (settingsOpen) {
                // Landing on a settings-home state (or any non-general sub-tab
                // history entry) returns to General instead of closing outright.
                if (e.state && e.state.settingsOpen) {
                    activateSettingsTab(e.state.settingsTab && e.state.settingsTab !== 'general' ? e.state.settingsTab : 'general');
                    return;
                }
                if (currentSettingsTab() !== 'general') {
                    activateSettingsTab('general');
                    return;
                }
            }
            closeSettings(true);
        });

        if (elements.settingsBtn && elements.settingsOverlay) {
            elements.settingsBtn.addEventListener('click', () => {
                const tabList = document.querySelector('.settings-tabs');
                if (tabList) { tabList.querySelectorAll('.settings-tab').forEach(btn => btn.classList.remove('active')); tabList.querySelector('[data-tab="general"]')?.classList.add('active'); }
                const settingsOverlay = elements.settingsOverlay;
                if (settingsOverlay) { settingsOverlay.querySelectorAll('.settings-tab-pane').forEach(pane => pane.classList.remove('active')); settingsOverlay.querySelector('#tab-general')?.classList.add('active'); }
                const currentIsDark = settings.theme === 'dark' || (!settings.theme && settings.lightTheme === false);
                if (elements.settingTheme) elements.settingTheme.checked = !currentIsDark;
                if (elements.settingResearchDefault) elements.settingResearchDefault.checked = !!settings.researchModeDefault;
                if (elements.settingInjectContext) elements.settingInjectContext.checked = settings.injectContext !== false;
                if (elements.settingProviderPriority) elements.settingProviderPriority.value = settings.providerPriority || '';
                if (elements.settingAppName) elements.settingAppName.value = settings.appDisplayName || 'RESEARCH_ASSISTANT';
                if (botNetworkInterval) { clearInterval(botNetworkInterval); botNetworkInterval = null; }
                history.pushState({ settingsOpen: true }, '');
                elements.settingsOverlay.classList.remove('hidden');
            });
        }
        if (elements.closeSettingsBtn && elements.settingsOverlay) elements.closeSettingsBtn.addEventListener('click', () => closeSettings(false));
        if (elements.settingsOverlay) elements.settingsOverlay.addEventListener('click', (e) => { if (e.target === elements.settingsOverlay) closeSettings(false); });
        if (elements.settingTheme) elements.settingTheme.addEventListener('change', () => { settings.lightTheme = elements.settingTheme.checked; settings.theme = settings.lightTheme ? 'light' : 'dark'; saveSettings(); applyTheme(); });
        if (elements.settingResearchDefault) elements.settingResearchDefault.addEventListener('change', () => { settings.researchModeDefault = elements.settingResearchDefault.checked; saveSettings(); if (elements.researchToggle && !elements.researchToggle.disabled) elements.researchToggle.checked = settings.researchModeDefault; });
        if (elements.settingInjectContext) elements.settingInjectContext.addEventListener('change', () => { settings.injectContext = elements.settingInjectContext.checked; saveSettings(); });
        if (elements.settingProviderPriority) elements.settingProviderPriority.addEventListener('change', () => { settings.providerPriority = elements.settingProviderPriority.value.trim(); saveSettings(); });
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
        initClock();
        if (elements.messagesContainer) {
            elements.messagesContainer.addEventListener('click', (e) => {
                // Clicks inside an opened analysis panel must not reopen the menu.
                if (e.target.closest('.thinking-container-wrapper')) {
                    return;
                }

                const agentBubble = e.target.closest('.message-bubble-agent');
                if (agentBubble && !e.target.closest('.copy-code-btn') && !e.target.closest('.message-collapse-toggle')) {
                    e.stopPropagation();
                    showBubbleOptions(agentBubble, e, false);
                    return;
                }

                const userBubble = e.target.closest('.message-bubble-user');
                if (userBubble && !e.target.closest('.message-collapse-toggle')) {
                    e.stopPropagation();
                    showBubbleOptions(userBubble, e, true);
                    return;
                }
            });
        }
    }

    // Switch the visible settings pane. Lazily loads each tab's data.
    function activateSettingsTab(targetTab) {
        document.querySelectorAll('.settings-tab').forEach(b => b.classList.toggle('active', b.getAttribute('data-tab') === targetTab));
        document.querySelectorAll('.settings-tab-pane').forEach(pane => pane.classList.remove('active'));
        document.getElementById(`tab-${targetTab}`)?.classList.add('active');
        if (botNetworkInterval) { clearInterval(botNetworkInterval); botNetworkInterval = null; }
        if (targetTab === 'user') loadMemories('USER');
        else if (targetTab === 'memory') loadMemories('MEMORY');
        else if (targetTab === 'skills') loadSkills();
        else if (targetTab === 'bots') { loadBusLog(); }
    }

    function currentSettingsTab() {
        const active = document.querySelector('.settings-tab.active');
        return active ? active.getAttribute('data-tab') : 'general';
    }

    function initSettingsTabs() {
        document.querySelectorAll('.settings-tab').forEach(btn => {
            btn.addEventListener('click', () => {
                const targetTab = btn.getAttribute('data-tab');
                if (targetTab === currentSettingsTab()) return;
                // Push a history entry for non-default tabs so the device Back
                // button returns to the General tab (settings home) before it
                // closes the whole modal — no more double-tap to get back.
                if (targetTab !== 'general') {
                    history.pushState({ settingsOpen: true, settingsTab: targetTab }, '');
                }
                activateSettingsTab(targetTab);
            });
        });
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
            modelRow.appendChild(modelSelect);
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

    function loadBotStatus() {
        fetch('/api/bots')
            .then(res => {
                if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                return res.json();
            })
            .then(data => { renderBotStatus(data); loadBusLog(); })
            .catch(err => console.error(err));
    }

    // ── Live capability registry (Task 7) ───────────────────────────────────
    // Poll /api/services/status and paint the sidebar [SERVICES_STATUS] panel:
    // olive-green dot = online, dusty-rose = offline; latency for OpenCode; a
    // ◆/◇ accent marks providers whose browser session is authed/expired.
    let servicesPollInterval = null;

    function fetchServicesStatus() {
        fetch('/api/services/status')
            .then(res => {
                if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                return res.json();
            })
            .then(renderServicesStatus)
            .catch(err => console.debug('services status fetch failed:', err));
    }

    function renderServicesStatus(data) {
        if (!data) return;
        document.querySelectorAll('#services-status-list .service-row').forEach(row => {
            const key = row.dataset.service;
            const svc = data[key];
            const dot = row.querySelector('.service-dot');
            const meta = row.querySelector('.service-meta');
            const online = !!(svc && svc.online);
            if (dot) {
                dot.classList.toggle('online', online);
                // Keep the live "breathing" blink only on online services.
                dot.classList.toggle('blinking', online);
            }
            // Auth accent (providers only; null = unknown/never-checked).
            const authed = svc ? svc.authenticated : undefined;
            row.classList.toggle('authed', authed === true);
            row.classList.toggle('auth-expired', authed === false);
            if (meta) {
                if (!svc) { meta.textContent = ''; }
                else if (typeof svc.latency_ms === 'number') { meta.textContent = svc.latency_ms < 1 ? '<1ms' : `${Math.round(svc.latency_ms)}ms`; }
                else if (authed === true) { meta.textContent = 'AUTH'; }
                else if (authed === false) { meta.textContent = 'EXPIRED'; }
                else { meta.textContent = online ? 'UP' : 'DOWN'; }
            }
        });
    }

    function startServicesPolling() {
        fetchServicesStatus();
        fetchPendingSkills();
        if (servicesPollInterval) clearInterval(servicesPollInterval);
        servicesPollInterval = setInterval(() => { fetchServicesStatus(); fetchPendingSkills(); }, 10000);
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

    function loadBusLog() {
        fetch('/api/bus')
            .then(res => {
                if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
                return res.json();
            })
            .then(data => renderBusLog(data))
            .catch(err => console.error(err));
    }

    function renderBusLog(data) {
        const containers = [
            document.getElementById('bus-log'),
            document.getElementById('diag-bus-log')
        ];
        const messages = [...(data.active || []), ...(data.archived || [])].slice(0, 30);
        containers.forEach(container => {
            if (!container) return;
            container.innerHTML = '';
            if (messages.length === 0) {
                container.innerHTML = '<div class="bus-log-entry" style="opacity:0.6;">BUS IDLE — NO TRANSACTIONS</div>';
                return;
            }
            messages.forEach(msg => {
                const entry = document.createElement('div');
                entry.className = 'bus-log-entry';
                const status = (msg.status || 'idle').toLowerCase();
                const when = msg.ts ? new Date(msg.ts * 1000).toLocaleTimeString() : '';
                entry.innerHTML = `
                    <span class="bus-route">${escapeHtml(msg.sender || '?')} → ${escapeHtml(msg.recipient || '?')}</span>
                    <span class="bus-status-${escapeHtml(status)}" style="margin-left:8px;">[${escapeHtml(status.toUpperCase())}]</span>
                    <span style="margin-left:8px; opacity:0.7;">${escapeHtml(when)}</span>
                    <div style="margin-top:2px; opacity:0.85;">${escapeHtml((msg.task || '').slice(0, 120))}</div>
                `;
                container.appendChild(entry);
            });
        });
    }

    function restartBot(botKey, btnElement) {
        if (btnElement) {
            btnElement.disabled = true;
            btnElement.textContent = 'RESTARTING...';
        }
        fetch('/api/bots/restart', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ bot: botKey })
        })
        .then(res => {
            if (res.status === 401) { window.location.href = '/login'; throw new Error('Not authenticated'); }
            if (!res.ok) throw new Error('Failed to restart bot');
            return res.json();
        })
        .then(data => {
            showNotification(`Restart command sent for ${botKey}`);
            loadBotStatus();
        })
        .catch(err => {
            alert(`Error: ${err.message}`);
        })
        .finally(() => {
            if (btnElement) {
                btnElement.disabled = false;
                btnElement.textContent = 'RESTART';
            }
        });
    }

    function renderBotStatus(status) {
        const containers = [
            elements.botNetworkStatus,
            document.getElementById('diag-bot-network-status')
        ];
        
        containers.forEach(container => {
            if (!container) return;
            container.innerHTML = '';
            
            // Render active turn
            const turnInfo = document.createElement('div');
            turnInfo.className = 'bot-status-turn';
            turnInfo.style.marginBottom = '10px';
            turnInfo.style.fontFamily = 'var(--font-mono)';
            turnInfo.style.fontSize = '11px';
            const active = status.turn?.active_turn || 'Idle';
            const hops = status.turn?.hop_count || 0;
            turnInfo.innerHTML = `<strong>ACTIVE TURN:</strong> <span class="cell-value highlight-yellow">${escapeHtml(active.toUpperCase())}</span> (HOPS: ${escapeHtml(String(hops))})`;
            container.appendChild(turnInfo);
            
            // Render bots
            const grid = document.createElement('div');
            grid.style.display = 'flex';
            grid.style.flexDirection = 'column';
            grid.style.gap = '6px';
            
            const renderCard = (botKey, name, info, extra = '') => {
                const card = document.createElement('div');
                card.className = 'meta-bento-cell';
                card.style.display = 'flex';
                card.style.justifyContent = 'space-between';
                card.style.alignItems = 'center';
                card.style.padding = '6px 10px';
                
                const dotClass = info.online ? 'online' : '';
                
                const leftDiv = document.createElement('div');
                leftDiv.style.display = 'flex';
                leftDiv.style.alignItems = 'center';
                leftDiv.style.gap = '8px';
                leftDiv.innerHTML = `
                    <span class="neon-dot ${dotClass}" style="width:6px; height:6px; background-color:${info.online ? 'var(--olive-green)' : 'var(--dusty-rose)'};"></span>
                    <span style="font-family:var(--font-grotesque); font-weight:700; font-size:11px; text-transform:uppercase;">${escapeHtml(name)}</span>
                `;
                
                const rightDiv = document.createElement('div');
                rightDiv.style.display = 'flex';
                rightDiv.style.alignItems = 'center';
                rightDiv.style.gap = '8px';
                
                const statusSpan = document.createElement('span');
                statusSpan.style.fontFamily = 'var(--font-mono)';
                statusSpan.style.fontSize = '10px';
                statusSpan.style.opacity = '0.8';
                statusSpan.textContent = extra;
                
                const restartBtn = document.createElement('button');
                restartBtn.className = 'zine-action-pill';
                restartBtn.style.padding = '2px 6px';
                restartBtn.style.fontSize = '9px';
                restartBtn.textContent = 'RESTART';
                restartBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    restartBot(botKey, restartBtn);
                });
                
                rightDiv.appendChild(statusSpan);
                rightDiv.appendChild(restartBtn);
                
                card.appendChild(leftDiv);
                card.appendChild(rightDiv);
                grid.appendChild(card);
            };
            
            if (status.bots?.gateway) {
                renderCard('gateway', 'Gateway', status.bots.gateway, status.bots.gateway.online ? `PID: ${status.bots.gateway.pid}` : 'OFFLINE');
            }
            if (status.bots?.bridge) {
                renderCard('bridge', 'Bridge', status.bots.bridge, status.bots.bridge.online ? `PID: ${status.bots.bridge.pid}` : 'OFFLINE');
            }
            if (status.bots?.openclaw) {
                const age = status.bots.openclaw.log_age_s != null ? `${status.bots.openclaw.log_age_s}s ago` : 'N/A';
                renderCard('openclaw', 'OpenClaw', status.bots.openclaw, status.bots.openclaw.online ? `ACTIVE (${age})` : 'OFFLINE');
            }
            if (status.opencode) {
                renderCard('ocserver', 'OpenCode Server', status.opencode, status.opencode.online ? 'ONLINE (4099)' : 'OFFLINE');
            }
            
            container.appendChild(grid);
        });
    }

    function showNotification(msg) {
        let toast = document.getElementById('retro-neon-toast');
        if (!toast) { toast = document.createElement('div'); toast.id = 'retro-neon-toast'; document.body.appendChild(toast); }
        toast.textContent = msg;
        toast.classList.remove('hidden');
        setTimeout(() => toast.classList.add('hidden'), 4000);
    }

    function updateDiagnosticsPanel() {
        const providerElem = document.getElementById('diag-provider');
        if (providerElem) providerElem.textContent = settings.providerPriority ? settings.providerPriority.split(',')[0].trim().toUpperCase() : 'AUTO';
        const logContainer = document.getElementById('diag-console-logs');
        if (logContainer) {
            const convo = conversations[activeConversationId];
            logContainer.innerHTML = (convo?.logs || []).map(l => `<div class="console-entry">&gt; ${escapeHtml(l)}</div>`).join('');
            logContainer.scrollTop = logContainer.scrollHeight;
        }
    }

    // ── Bot Network Consolidation (Task 7) ──────────────────────────────────

    // Live bot consoles: ring buffer of recent stdout/stderr lines per bot,
    // streamed over the WebSocket from the server's log tailer.
    const botConsoleBuffers = { gateway: [], bridge: [], openclaw: [] };
    const BOT_CONSOLE_MAX = 200;
    let activeConsoleBot = 'bridge';

    const BOT_CONSOLE_LABELS = {
        gateway: 'IM_MINKOOK // GATEWAY',
        bridge: 'ROKETPUNCHABLUU // BRIDGE',
        openclaw: 'FASHION // OPENCLAW',
    };

    function seedBotConsoles(consoles) {
        if (!consoles) return;
        Object.keys(consoles).forEach(bot => {
            const lines = consoles[bot] || [];
            botConsoleBuffers[bot] = lines.slice(-BOT_CONSOLE_MAX);
        });
        renderBotConsole();
    }

    function appendBotConsoleLines(bot, lines) {
        if (!bot || !lines || !lines.length) return;
        if (!botConsoleBuffers[bot]) botConsoleBuffers[bot] = [];
        botConsoleBuffers[bot].push(...lines);
        if (botConsoleBuffers[bot].length > BOT_CONSOLE_MAX) {
            botConsoleBuffers[bot] = botConsoleBuffers[bot].slice(-BOT_CONSOLE_MAX);
        }
        // Reflect a fresh-activity badge on the tab even when not selected.
        const tab = document.querySelector(`.bot-console-tab[data-bot="${bot}"]`);
        if (tab && bot !== activeConsoleBot) tab.classList.add('has-activity');
        if (bot === activeConsoleBot) renderBotConsole();
    }

    function renderBotConsole() {
        const out = document.getElementById('bot-live-console');
        if (!out) return;
        const lines = botConsoleBuffers[activeConsoleBot] || [];
        if (!lines.length) {
            out.innerHTML = `<div class="console-entry console-empty">No console output yet for ${escapeHtml(BOT_CONSOLE_LABELS[activeConsoleBot] || activeConsoleBot)}.</div>`;
        } else {
            out.innerHTML = lines.map(l => {
                const cls = /error|trace|exception|fail|critical/i.test(l) ? 'console-entry console-err'
                          : /warn/i.test(l) ? 'console-entry console-warn' : 'console-entry';
                return `<div class="${cls}">${escapeHtml(l)}</div>`;
            }).join('');
        }
        out.scrollTop = out.scrollHeight;
    }

    function selectConsoleBot(bot) {
        activeConsoleBot = bot;
        document.querySelectorAll('.bot-console-tab').forEach(tab => {
            const isActive = tab.dataset.bot === bot;
            tab.classList.toggle('active', isActive);
            if (isActive) tab.classList.remove('has-activity');
        });
        renderBotConsole();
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
        document.querySelectorAll('.bot-console-tab').forEach(tab => {
            tab.addEventListener('click', () => selectConsoleBot(tab.dataset.bot));
        });
        const capBtn = document.getElementById('automation-capture-btn');
        if (capBtn) capBtn.addEventListener('click', requestBrowserCapture);
        const streamBtn = document.getElementById('screencast-toggle-btn');
        if (streamBtn) streamBtn.addEventListener('click', toggleScreencast);
        // Human-in-the-loop steering (Task 3): clicks on the live frame inject
        // into the mirrored Playwright page.
        const viewerImg = document.getElementById('automation-viewer-img');
        if (viewerImg) viewerImg.addEventListener('click', handleViewerClick);
        document.querySelectorAll('.action-trigger-btn[data-restart]').forEach(btn => {
            btn.addEventListener('click', () => triggerBotRestart(btn.dataset.restart));
        });
        selectConsoleBot(activeConsoleBot);
    }

    // Interactive generative art: each tap regrows the botanical specimen with
    // new leaf curves and blooms. Pure SVG, on-theme palette.
    function initArtCanvas() {
        const wrapper = document.getElementById('art-canvas-wrapper');
        const svg = document.getElementById('art-plant-svg');
        const coordTag = document.getElementById('art-coord-tag');
        if (!wrapper || !svg) return;

        const BLOOM_COLORS = ['var(--dusty-rose)', 'var(--turmeric-saffron)', 'var(--olive-green)', 'var(--slate-periwinkle)'];
        const rnd = (min, max) => min + Math.random() * (max - min);

        function grow() {
            const stemTop = rnd(18, 30);
            let paths = `<path d="M50 95 V${stemTop.toFixed(0)}" stroke-dasharray="2 2" />`;
            const leafCount = Math.round(rnd(2, 5));
            for (let i = 0; i < leafCount; i++) {
                const y = rnd(stemTop + 6, 78);
                const dir = i % 2 === 0 ? -1 : 1;
                const spread = rnd(18, 32) * dir;
                const cx = 50 + spread;
                const cy = y - rnd(6, 16);
                paths += `<path d="M50 ${y.toFixed(0)} Q${cx.toFixed(0)} ${cy.toFixed(0)} ${(50 + spread * 0.4).toFixed(0)} ${(y - rnd(2, 8)).toFixed(0)}" fill="none" />`;
            }
            // Blooms
            const blooms = Math.round(rnd(1, 3));
            for (let i = 0; i < blooms; i++) {
                const bx = rnd(20, 80), by = rnd(stemTop - 4, stemTop + 14), r = rnd(2, 4.5);
                const color = BLOOM_COLORS[Math.floor(Math.random() * BLOOM_COLORS.length)];
                paths += `<circle cx="${bx.toFixed(0)}" cy="${by.toFixed(0)}" r="${r.toFixed(1)}" fill="${color}" />`;
            }
            svg.innerHTML = paths;
            if (coordTag) coordTag.textContent = `COORD: ${rnd(10, 90).toFixed(1)}/${rnd(10, 90).toFixed(1)}`;
            wrapper.classList.remove('art-pulse');
            // Force reflow to restart the animation
            void wrapper.offsetWidth;
            wrapper.classList.add('art-pulse');
        }

        wrapper.addEventListener('click', grow);
    }

    function setMobileView(view) {
        document.body.className = document.body.className.replace(/mobile-view-\w+/g, '') + ` mobile-view-${view}`;
        // Keep the saffron highlight on the tab matching the visible view
        document.querySelectorAll('.mobile-tab').forEach(tab => {
            tab.classList.toggle('active', tab.getAttribute('data-view') === view);
        });
        if (view === 'diag') { loadBotStatus(); loadBotConfig(); }
    }

    function initClock() {
        const clockElem = document.getElementById('header-clock');
        if (clockElem) setInterval(() => clockElem.textContent = new Date().toTimeString().split(' ')[0], 1000);
    }

    function init() {
        applyTheme();
        applyAppName();
        mountZineDropdowns(document);
        if (elements.researchToggle) elements.researchToggle.checked = settings.researchModeDefault !== false;
        renderHistoryList();
        loadActiveConversation();
        initEvents();
        connectWebSocket();
        loadDirectory('');
        setMobileView('workspace');
        // Eager-load bot identities so chat-bubble names/pfps render immediately,
        // and populate the right-rail customization editor.
        loadBotConfig(false).then(() => { refreshChatAvatars(); renderBotConfigEditor(); loadBotStatus(); });
        initArtCanvas();
        initBotNetworkControls();
        startServicesPolling();
    }

    document.addEventListener('DOMContentLoaded', init);
})();
