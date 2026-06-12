// app.js
// Research Assistant WebUI Controller

(function() {
    let socket = null;
    let reconnectTimeout = null;
    let reconnectDelay = 1000;
    const maxReconnectDelay = 16000;

    let conversations = JSON.parse(localStorage.getItem('research_conversations') || '{}');
    let activeConversationId = localStorage.getItem('active_conversation_id') || null;
    let currentPath = '';

    // UI Elements
    const elements = {
        statusIndicator: document.getElementById('status-indicator'),
        chatInputForm: document.getElementById('chat-input-form'),
        chatInput: document.getElementById('chat-input'),
        messagesContainer: document.getElementById('messages-container'),
        taskBoard: document.getElementById('task-board'),
        logsConsole: document.getElementById('logs-console'),
        logsDetails: document.getElementById('logs-details'),
        stopBtn: document.getElementById('stop-btn'),
        fileList: document.getElementById('file-list'),
        breadcrumbs: document.getElementById('breadcrumbs'),
        scaffoldingChips: document.getElementById('scaffolding-chips'),
        sidebar: document.getElementById('sidebar'),
        menuBtn: document.getElementById('menu-btn'),
        closeSidebarBtn: document.getElementById('close-sidebar-btn'),
        filesToggleBtn: document.getElementById('files-toggle-btn'),
        closeOpsBtn: document.getElementById('close-ops-btn'),
        opsPanel: document.getElementById('ops-panel'),
        historyList: document.getElementById('history-list'),
        sendBtn: document.getElementById('send-btn'),
        researchToggle: document.getElementById('research-toggle'),
        newChatBtn: document.getElementById('new-chat-btn')
    };

    // Active typewriter and elapsed timers
    let typewriterInterval = null;
    let isTypewriterActive = false;
    let skipTypewriterFunc = null;
    let activeStepTimer = null;
    let currentStepsData = {};

    // ---------------------------------------------------------
    // Local Storage & History Helpers
    // ---------------------------------------------------------
    function saveConversations() {
        localStorage.setItem('research_conversations', JSON.stringify(conversations));
        localStorage.setItem('active_conversation_id', activeConversationId);
    }

    function createNewConversation(prompt) {
        const id = 'conv_' + Date.now();
        conversations[id] = {
            id: id,
            prompt: prompt,
            messages: [
                { sender: 'user', text: prompt }
            ],
            logs: [],
            steps: {},
            timestamp: new Date().toISOString()
        };
        activeConversationId = id;
        saveConversations();
        renderHistoryList();
        return id;
    }

    function renderHistoryList() {
        if (!elements.historyList) return;
        elements.historyList.innerHTML = '';
        const sortedConvos = Object.values(conversations).sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
        
        if (sortedConvos.length === 0) {
            elements.historyList.innerHTML = '<div class="empty-state">No history yet.</div>';
            return;
        }

        sortedConvos.forEach(convo => {
            const item = document.createElement('div');
            item.className = `history-item ${convo.id === activeConversationId ? 'active' : ''}`;
            
            const titleSpan = document.createElement('span');
            titleSpan.className = 'history-item-title';
            titleSpan.textContent = convo.prompt;
            titleSpan.title = convo.prompt;
            titleSpan.addEventListener('click', () => {
                selectConversation(convo.id);
                // Collapse sidebar on mobile
                if (window.innerWidth < 1024) {
                    elements.sidebar.classList.add('collapsed');
                }
            });
            item.appendChild(titleSpan);

            const actionsDiv = document.createElement('div');
            actionsDiv.className = 'history-item-actions';

            const renameBtn = document.createElement('button');
            renameBtn.className = 'history-action-btn';
            renameBtn.innerHTML = '✏️';
            renameBtn.title = 'Rename session';
            renameBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                const newTitle = prompt('Enter new session name:', convo.prompt);
                if (newTitle && newTitle.trim()) {
                    convo.prompt = newTitle.trim();
                    saveConversations();
                    renderHistoryList();
                }
            });

            const deleteBtn = document.createElement('button');
            deleteBtn.className = 'history-action-btn';
            deleteBtn.innerHTML = '🗑️';
            deleteBtn.title = 'Delete session';
            deleteBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (confirm('Are you sure you want to delete this session?')) {
                    delete conversations[convo.id];
                    if (activeConversationId === convo.id) {
                        activeConversationId = null;
                    }
                    saveConversations();
                    renderHistoryList();
                    loadActiveConversation();
                }
            });

            actionsDiv.appendChild(renameBtn);
            actionsDiv.appendChild(deleteBtn);
            item.appendChild(actionsDiv);

            elements.historyList.appendChild(item);
        });
    }

    function selectConversation(id) {
        activeConversationId = id;
        saveConversations();
        renderHistoryList();
        loadActiveConversation();
    }

    function loadActiveConversation() {
        if (!elements.messagesContainer) return;
        elements.messagesContainer.innerHTML = '';
        if (!activeConversationId || !conversations[activeConversationId]) {
            // Show welcome message
            appendSystemMessage("Welcome to the Research Assistant. Query the agent stack below. Generates reports, downloads files, and analyzes financial markets.");
            renderTaskBoard({});
            renderLogs([]);
            return;
        }

        const convo = conversations[activeConversationId];
        
        // Append messages
        convo.messages.forEach(msg => {
            if (msg.sender === 'user') {
                appendUserMessage(msg.text, false);
            } else if (msg.sender === 'agent') {
                appendAgentMessage(msg.text, false, false);
            } else {
                appendSystemMessage(msg.text);
            }
        });

        // Set steps and logs
        currentStepsData = convo.steps || {};
        renderTaskBoard(currentStepsData);
        renderLogs(convo.logs || []);
    }

    // ---------------------------------------------------------
    // Markdown Formatter (HTML builder)
    // ---------------------------------------------------------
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
        // Escape HTML to prevent code execution
        let html = escapeHtml(text);

        // 1. Code blocks: ```lang\ncode``` or ```code```
        html = html.replace(/```(\w*)\n([\s\S]*?)```/g, function(match, lang, code) {
            return `<div class="code-block-wrapper" style="position:relative; margin: 10px 0;">
                <button class="copy-btn" onclick="copyTextToClipboard(this)" style="position:absolute; top:8px; right:8px; background:var(--bg-tertiary); border:1px solid var(--border-color); border-radius:4px; padding:3px 8px; font-size:0.75rem; color:var(--text-secondary); cursor:pointer;">Copy</button>
                <pre style="background:#0d0d0f; border:1px solid var(--border-color); border-radius:8px; padding:15px; overflow:auto; margin:0;"><code class="language-${lang}">${code.trim()}</code></pre>
            </div>`;
        });

        // 2. Blockquotes: lines starting with "> "
        html = html.replace(/^\s*&gt;\s+(.+)$/gm, '<blockquote style="border-left: 4px solid var(--accent-blue); padding-left: 10px; margin: 10px 0; color: var(--text-secondary);">$1</blockquote>');

        // 3. Headers
        html = html.replace(/^### (.*$)/gim, '<h3 style="color:var(--accent-blue); margin-top:15px; margin-bottom:5px;">$1</h3>');
        html = html.replace(/^## (.*$)/gim, '<h2 style="color:var(--accent-blue); margin-top:20px; margin-bottom:10px;">$1</h2>');
        html = html.replace(/^# (.*$)/gim, '<h1 style="color:var(--accent-blue); margin-top:25px; margin-bottom:10px;">$1</h1>');

        // 4. Horizontal rules
        html = html.replace(/^---$/gm, '<hr style="border: 0; border-top: 1px solid var(--border-color); margin: 15px 0;">');

        // 5. Images: ![alt](url)
        html = html.replace(/!\[([^\]]*)\]\((.*?)\)/g, '<img src="$2" alt="$1" style="max-width:100%; max-height:400px; border-radius:8px; display:block; margin: 10px 0; border: 1px solid var(--border-color);">');

        // 6. Links: [label](url)
        html = html.replace(/\[([^\]]*)\]\((.*?)\)/g, '<a href="$2" target="_blank" style="color:var(--accent-blue); text-decoration:underline; font-weight:500;">$1</a>');

        // 7. Bold: **text**
        html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

        // 8. Italic: *text* or _text_
        html = html.replace(/\*([^*]+)\*/g, '<em>$1</em>');
        html = html.replace(/_([^_]+)_/g, '<em>$1</em>');

        // 9. Inline code: `code`
        html = html.replace(/`([^`\n]+)`/g, '<code style="background-color: var(--bg-tertiary); padding: 2px 6px; border-radius: 4px; font-family: monospace; font-size: 0.9em; border: 1px solid var(--border-color);">$1</code>');

        // 10. Bullet points: lines starting with "- " or "* "
        html = html.replace(/^(?:-|\*)\s+(.+)$/gm, '<li>$1</li>');
        // Wrap adjacent li elements in ul
        html = html.replace(/(<li>.*<\/li>)/g, '<ul>$1</ul>');
        html = html.replace(/<\/ul>\s*<ul>/g, ''); // Join adjacent uls

        // 11. Numbered lists: lines starting with "1. ", "2. ", etc.
        html = html.replace(/^\d+\.\s+(.+)$/gm, '<li>$1</li>');
        html = html.replace(/(<li>.*<\/li>)/g, '<ol>$1</ol>');
        html = html.replace(/<\/ol>\s*<ol>/g, ''); // Join adjacent ols

        // 12. Line breaks
        html = html.replace(/\n/g, '<br>');

        return html;
    }

    // Export to global scope for the copy button onclick
    window.copyTextToClipboard = function(btn) {
        const wrapper = btn.closest('.code-block-wrapper');
        const codeElement = wrapper.querySelector('code');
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

    // ---------------------------------------------------------
    // Chat Message Rendering
    // ---------------------------------------------------------
    function appendUserMessage(text, save = true) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message user-message';
        msgDiv.innerHTML = `
            <div class="message-content">
                <p>${escapeHtml(text).replace(/\n/g, '<br>')}</p>
            </div>
        `;
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);

        if (save && activeConversationId && conversations[activeConversationId]) {
            conversations[activeConversationId].messages.push({ sender: 'user', text: text });
            saveConversations();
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

    function appendAgentMessage(text, useTypewriter = true, save = true) {
        const msgDiv = document.createElement('div');
        msgDiv.className = 'message agent-message';
        
        const contentDiv = document.createElement('div');
        contentDiv.className = 'message-content';
        msgDiv.appendChild(contentDiv);
        elements.messagesContainer.appendChild(msgDiv);
        scrollToBottom(elements.messagesContainer);

        const formattedHtml = formatMarkdown(text);

        if (useTypewriter) {
            isTypewriterActive = true;
            let currentLength = 0;
            
            // Typewriter effect variables
            const speed = 25; // ms per chunk
            const stepSize = 3; // chars per tick
            
            // Setup skip click handler
            const skipHandler = () => {
                clearInterval(typewriterInterval);
                contentDiv.innerHTML = formattedHtml;
                isTypewriterActive = false;
                scrollToBottom(elements.messagesContainer);
                msgDiv.removeEventListener('click', skipHandler);
            };
            skipTypewriterFunc = skipHandler;
            msgDiv.addEventListener('click', skipHandler);
            msgDiv.style.cursor = 'pointer';
            msgDiv.title = 'Click to skip typewriter effect';

            typewriterInterval = setInterval(() => {
                currentLength += stepSize;
                if (currentLength >= text.length) {
                    clearInterval(typewriterInterval);
                    contentDiv.innerHTML = formattedHtml;
                    isTypewriterActive = false;
                    msgDiv.removeEventListener('click', skipHandler);
                    msgDiv.style.cursor = '';
                    msgDiv.title = '';
                } else {
                    contentDiv.innerHTML = formatMarkdown(text.slice(0, currentLength)) + '<span class="typewriter-cursor">|</span>';
                }
                scrollToBottom(elements.messagesContainer);
            }, speed);
        } else {
            contentDiv.innerHTML = formattedHtml;
        }

        scrollToBottom(elements.messagesContainer);

        if (save && activeConversationId && conversations[activeConversationId]) {
            conversations[activeConversationId].messages.push({ sender: 'agent', text: text });
            saveConversations();
        }
    }

    function scrollToBottom(container) {
        if (!container) return;
        container.scrollTop = container.scrollHeight;
    }

    // ---------------------------------------------------------
    // Task Board (Step) Renderer & Ticker
    // ---------------------------------------------------------
    function renderTaskBoard(steps) {
        if (!elements.taskBoard) return;
        elements.taskBoard.innerHTML = '';
        currentStepsData = steps || {};
        
        const stepEntries = Object.entries(currentStepsData);
        if (stepEntries.length === 0) {
            elements.taskBoard.innerHTML = '<div class="empty-state">No active query running.</div>';
            return;
        }

        stepEntries.forEach(([stepName, stepData]) => {
            const stepDiv = document.createElement('div');
            stepDiv.className = `task-step ${stepData.status || ''}`;
            stepDiv.id = `step-${stepName}`;

            stepDiv.innerHTML = `
                <div class="task-step-info">
                    <span class="task-step-emoji">${stepData.emoji || '⚙️'}</span>
                    <span class="task-step-name">${stepName}</span>
                </div>
                <span class="task-step-time">${stepData.duration ? stepData.duration.toFixed(1) : '0.0'}s</span>
            `;
            elements.taskBoard.appendChild(stepDiv);
        });

        // Toggle active timer if there is an active step
        const hasActiveStep = stepEntries.some(([_, data]) => data.status === 'active');
        if (hasActiveStep) {
            startStepTimer();
        } else {
            stopStepTimer();
        }
    }

    function startStepTimer() {
        if (activeStepTimer) return;
        activeStepTimer = setInterval(() => {
            let updated = false;
            Object.entries(currentStepsData).forEach(([stepName, stepData]) => {
                if (stepData.status === 'active') {
                    stepData.duration = (stepData.duration || 0) + 0.1;
                    const timeSpan = document.querySelector(`#step-${stepName} .task-step-time`);
                    if (timeSpan) {
                        timeSpan.textContent = `${stepData.duration.toFixed(1)}s`;
                    }
                    updated = true;
                }
            });
            if (updated && activeConversationId && conversations[activeConversationId]) {
                conversations[activeConversationId].steps = currentStepsData;
                saveConversations();
            }
        }, 100);
    }

    function stopStepTimer() {
        if (activeStepTimer) {
            clearInterval(activeStepTimer);
            activeStepTimer = null;
        }
    }

    // ---------------------------------------------------------
    // Reasoning Logs Console
    // ---------------------------------------------------------
    function renderLogs(logs) {
        if (!elements.logsConsole) return;
        if (!logs || logs.length === 0) {
            elements.logsConsole.textContent = 'Console idle...';
            return;
        }
        elements.logsConsole.textContent = logs.join('\n');
        scrollToBottom(elements.logsConsole);
    }

    // ---------------------------------------------------------
    // Bounded File Explorer
    // ---------------------------------------------------------
    function loadDirectory(path) {
        currentPath = path;
        fetch(`/api/files?path=${encodeURIComponent(path)}`)
            .then(res => {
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
        
        // Root breadcrumb
        const rootSpan = document.createElement('span');
        rootSpan.className = 'breadcrumb-item';
        rootSpan.textContent = 'Workspace';
        rootSpan.addEventListener('click', () => loadDirectory(''));
        elements.breadcrumbs.appendChild(rootSpan);

        if (!path) return;

        const parts = path.split('/');
        let accumulatedPath = '';
        parts.forEach((part, index) => {
            if (!part) return;
            accumulatedPath += (accumulatedPath ? '/' : '') + part;
            
            const breadcrumbSpan = document.createElement('span');
            breadcrumbSpan.className = 'breadcrumb-item';
            breadcrumbSpan.textContent = part;
            
            // Capture path in closure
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

            // Actions handlers
            if (file.isDir) {
                li.querySelector('.download-btn').addEventListener('click', (e) => {
                    e.stopPropagation();
                    loadDirectory(file.path);
                });
                li.addEventListener('click', () => {
                    loadDirectory(file.path);
                });
            } else {
                li.querySelector('.preview-btn').addEventListener('click', (e) => {
                    e.stopPropagation();
                    previewFile(file.path, file.name);
                });
                li.querySelector('.download-btn').addEventListener('click', (e) => {
                    e.stopPropagation();
                    triggerFileDownload(file.path);
                });
                li.addEventListener('click', () => {
                    previewFile(file.path, file.name);
                });
            }

            elements.fileList.appendChild(li);
        });
    }

    function previewFile(filePath, fileName) {
        // Show loading modal
        const modal = document.createElement('div');
        modal.id = 'preview-modal';
        modal.style.position = 'fixed';
        modal.style.top = '0';
        modal.style.left = '0';
        modal.style.width = '100vw';
        modal.style.height = '100vh';
        modal.style.backgroundColor = 'rgba(18, 18, 20, 0.95)';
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
                    <button id="modal-download-btn" class="btn" style="background-color: var(--bg-tertiary); border: 1px solid var(--border-color); color:var(--text-primary)">Download</button>
                    <button id="modal-close-btn" class="icon-btn" style="width:36px; height:36px; font-size:1rem; display:flex; align-items:center; justify-content:center; border-radius:50%; background:none; border:none; color:var(--text-primary); cursor:pointer;">✕</button>
                </div>
            </div>
            <div id="modal-body" style="flex:1; overflow:auto; background-color:#0d0d0f; border: 1px solid var(--border-color); border-radius: 8px; padding:15px; font-family: monospace; font-size:0.85rem; color:#e6e6fa; white-space:pre-wrap;">Loading file content...</div>
        `;

        document.body.appendChild(modal);

        const closeBtn = modal.querySelector('#modal-close-btn');
        closeBtn.addEventListener('click', () => modal.remove());
        modal.querySelector('#modal-download-btn').addEventListener('click', () => triggerFileDownload(filePath));

        // Close on Esc
        const escHandler = (e) => {
            if (e.key === 'Escape') {
                modal.remove();
                document.removeEventListener('keydown', escHandler);
            }
        };
        document.addEventListener('keydown', escHandler);

        fetch(`/api/download?path=${encodeURIComponent(filePath)}`)
            .then(res => {
                if (!res.ok) throw new Error('Failed to load file content');
                const contentType = res.headers.get('Content-Type') || '';
                if (contentType.includes('application/octet-stream') && !fileName.endsWith('.csv') && !fileName.endsWith('.log')) {
                    throw new Error('This file format is binary. Download it instead of previewing.');
                }
                return res.text();
            })
            .then(content => {
                modal.querySelector('#modal-body').textContent = content;
            })
            .catch(err => {
                modal.querySelector('#modal-body').innerHTML = `<span style="color:var(--accent-red)">Error: ${escapeHtml(err.message)}</span>`;
            });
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

    // ---------------------------------------------------------
    // WebSocket Client Core Logic
    // ---------------------------------------------------------
    function connectWebSocket() {
        if (socket) {
            socket.close();
        }

        const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsHost = window.location.hostname || 'localhost';
        const wsUrl = `${wsProto}//${wsHost}:5001`;

        updateStatus('connecting');

        socket = new WebSocket(wsUrl);

        socket.onopen = () => {
            console.log('WebSocket connection established.');
            updateStatus('online');
            reconnectDelay = 1000; // Reset backoff delay
            if (reconnectTimeout) {
                clearTimeout(reconnectTimeout);
                reconnectTimeout = null;
            }
        };

        socket.onmessage = (event) => {
            const data = JSON.parse(event.data);
            handleWebSocketMessage(data);
        };

        socket.onclose = (event) => {
            console.log('WebSocket connection closed. Reconnecting...');
            updateStatus('offline');
            socket = null;
            
            // Exponential backoff reconnect
            if (reconnectTimeout) clearTimeout(reconnectTimeout);
            reconnectTimeout = setTimeout(() => {
                reconnectDelay = Math.min(reconnectDelay * 2, maxReconnectDelay);
                connectWebSocket();
            }, reconnectDelay);
        };

        socket.onerror = (err) => {
            console.error('WebSocket error:', err);
            socket.close();
        };
    }

    function updateStatus(status) {
        if (!elements.statusIndicator) return;
        elements.statusIndicator.className = 'status-indicator';
        if (status === 'online') {
            elements.statusIndicator.classList.add('online');
            elements.statusIndicator.textContent = 'Online';
        } else if (status === 'connecting') {
            elements.statusIndicator.textContent = 'Connecting...';
        } else {
            elements.statusIndicator.classList.add('offline');
            elements.statusIndicator.textContent = 'Offline';
        }
    }

    function handleWebSocketMessage(data) {
        const msgType = data.type;
        const state = data.state;

        if (msgType === 'sync') {
            handleStateSync(state);
        } else if (msgType === 'state') {
            handleStateUpdate(state);
        } else if (msgType === 'answer') {
            if (isTypewriterActive && skipTypewriterFunc) {
                skipTypewriterFunc();
            }
            appendAgentMessage(data.answer, true, true);
            handleStateUpdate(state);
        } else if (msgType === 'error') {
            appendSystemMessage(`Error: ${data.message}`);
            if (state) {
                handleStateUpdate(state);
            }
        }
    }

    function handleStateSync(state) {
        if (!state) return;
        
        // If server is actively running a query, we must bind our interface to it
        if (state.step && state.step !== 'idle') {
            let prompt = 'Active Research';
            if (state.logs && state.logs.length > 0) {
                for (const line of state.logs) {
                    const match = line.match(/^Starting research for:\s*'(.*)'$/);
                    if (match) {
                        prompt = match[1];
                        break;
                    }
                }
            }

            // Sync with current local history or create
            let foundConvoId = null;
            Object.values(conversations).forEach(convo => {
                if (convo.prompt === prompt && (convo.messages.length > 0)) {
                    foundConvoId = convo.id;
                }
            });

            if (!foundConvoId) {
                foundConvoId = createNewConversation(prompt);
            }
            activeConversationId = foundConvoId;
            saveConversations();

            // Set convo details
            conversations[activeConversationId].logs = state.logs || [];
            conversations[activeConversationId].steps = state.steps || {};
            saveConversations();
            
            renderHistoryList();
            loadActiveConversation();
        } else {
            loadActiveConversation();
        }

        applyUIStepState(state.step);
    }

    function handleStateUpdate(state) {
        if (!state) return;

        if (activeConversationId && conversations[activeConversationId]) {
            conversations[activeConversationId].logs = state.logs || [];
            conversations[activeConversationId].steps = state.steps || {};
            saveConversations();
        }

        renderTaskBoard(state.steps || {});
        renderLogs(state.logs || []);
        applyUIStepState(state.step);
    }

    function applyUIStepState(step) {
        const isRunning = step === 'starting' || step === 'running';
        
        if (elements.chatInput) elements.chatInput.disabled = isRunning;
        if (elements.sendBtn) elements.sendBtn.disabled = isRunning;
        if (elements.researchToggle) elements.researchToggle.disabled = isRunning;
        
        if (isRunning) {
            if (elements.stopBtn) elements.stopBtn.classList.remove('hidden');
            if (elements.scaffoldingChips) {
                elements.scaffoldingChips.style.pointerEvents = 'none';
                elements.scaffoldingChips.style.opacity = '0.5';
            }
            if (elements.opsPanel) elements.opsPanel.classList.remove('collapsed');
        } else {
            if (elements.stopBtn) elements.stopBtn.classList.add('hidden');
            if (elements.scaffoldingChips) {
                elements.scaffoldingChips.style.pointerEvents = '';
                elements.scaffoldingChips.style.opacity = '1';
            }
            stopStepTimer();
        }
    }

    // ---------------------------------------------------------
    // Event Listeners & Bootstrapping
    // ---------------------------------------------------------
    function initEvents() {
        if (elements.chatInputForm) {
            elements.chatInputForm.addEventListener('submit', (e) => {
                e.preventDefault();
                const prompt = elements.chatInput.value.trim();
                if (!prompt) return;
                if (!socket || socket.readyState !== WebSocket.OPEN) {
                    appendSystemMessage("Cannot send query. WebSocket is disconnected.");
                    return;
                }

                if (!activeConversationId || !conversations[activeConversationId]) {
                    createNewConversation(prompt);
                } else {
                    appendUserMessage(prompt, true);
                }

                const researchMode = elements.researchToggle ? elements.researchToggle.checked : true;
                socket.send(JSON.stringify({
                    type: 'query',
                    prompt: prompt,
                    researchMode: researchMode
                }));

                elements.chatInput.value = '';
                elements.chatInput.rows = 1;
                elements.chatInput.style.height = 'auto';

                loadActiveConversation();
            });
        }

        if (elements.newChatBtn) {
            elements.newChatBtn.addEventListener('click', () => {
                selectConversation(null);
                if (window.innerWidth < 1024) {
                    elements.sidebar.classList.add('collapsed');
                }
            });
        }

        if (elements.chatInput) {
            elements.chatInput.addEventListener('input', () => {
                elements.chatInput.style.height = 'auto';
                elements.chatInput.style.height = `${elements.chatInput.scrollHeight}px`;
            });

            elements.chatInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    elements.chatInputForm.dispatchEvent(new Event('submit'));
                }
            });
        }

        if (elements.stopBtn) {
            elements.stopBtn.addEventListener('click', () => {
                if (socket && socket.readyState === WebSocket.OPEN) {
                    socket.send(JSON.stringify({ type: 'stop' }));
                }
            });
        }

        if (elements.scaffoldingChips) {
            elements.scaffoldingChips.addEventListener('click', (e) => {
                const chip = e.target.closest('.chip');
                if (!chip) return;
                const prompt = chip.getAttribute('data-prompt');
                if (elements.chatInput) {
                    elements.chatInput.value = prompt;
                    elements.chatInput.focus();
                    elements.chatInput.style.height = 'auto';
                    elements.chatInput.style.height = `${elements.chatInput.scrollHeight}px`;
                }
            });
        }

        // Mobile side drawer toggles
        if (elements.menuBtn) {
            elements.menuBtn.addEventListener('click', () => {
                elements.sidebar.classList.remove('collapsed');
            });
        }
        if (elements.closeSidebarBtn) {
            elements.closeSidebarBtn.addEventListener('click', () => {
                elements.sidebar.classList.add('collapsed');
            });
        }
        if (elements.filesToggleBtn) {
            elements.filesToggleBtn.addEventListener('click', () => {
                elements.opsPanel.classList.remove('collapsed');
            });
        }
        if (elements.closeOpsBtn) {
            elements.closeOpsBtn.addEventListener('click', () => {
                elements.opsPanel.classList.add('collapsed');
            });
        }

        if (elements.logsDetails) {
            elements.logsDetails.addEventListener('toggle', () => {
                if (elements.logsDetails.open) {
                    scrollToBottom(elements.logsConsole);
                }
            });
        }
    }

    function init() {
        renderHistoryList();
        loadActiveConversation();
        initEvents();
        connectWebSocket();
        loadDirectory('');
    }

    // Initialize on page load
    document.addEventListener('DOMContentLoaded', init);
})();
