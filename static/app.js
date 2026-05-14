/**
 * AI 漫剧工作流 v4.1
 * 关键词 → 大纲 → 完整故事
 * 新增：Toast通知 / 字数统计 / 自动草稿 / 撤销删除
 */
let rowCounter = 1;
const abortControllers = new Map();
let toastTimer = null;

document.addEventListener('DOMContentLoaded', () => {
    checkConfig();
    restoreDrafts();
    document.addEventListener('keydown', e => {
        if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
            const row = document.activeElement?.closest('.workflow-row');
            if (row) runOutline(row);
        }
    });
    // 自动保存草稿（每30秒）
    setInterval(saveDrafts, 30000);
});

// ==================== Toast 通知 ====================
function showToast(msg, type = 'info') {
    let container = document.getElementById('toastContainer');
    if (!container) {
        container = document.createElement('div');
        container.id = 'toastContainer';
        container.className = 'toast-container';
        document.body.appendChild(container);
    }
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    const icons = { info: 'ℹ️', success: '✅', error: '❌', warning: '⚠️' };
    toast.innerHTML = `<span class="toast-icon">${icons[type] || icons.info}</span><span class="toast-msg">${msg}</span>`;
    container.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('show'));
    setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

// ==================== 错误处理 ====================
async function throwIfNotOk(r) {
    if (r.ok) return;
    const text = await r.text().catch(() => '生成失败');
    try { const j = JSON.parse(text); throw new Error(j.detail || '生成失败'); } catch(e) { if (e.message !== '生成失败') throw e; }
    throw new Error(text.slice(0, 200) || '生成失败');
}

// ==================== 配置检查 ====================
async function checkConfig() {
    const badge = document.getElementById('configBadge');
    try {
        const r = await fetch(`/api/config-status?t=${Date.now()}`);
        const d = await r.json();
        if (d.error) { badge.className = 'config-badge error'; badge.textContent = '⚠ 配置错误'; return; }
        const allReady = d.ai_outline?.ready && d.ai_story?.ready;
        const imgReady = d.gpt_image?.ready;
        if (allReady) {
            badge.className = 'config-badge all-ready';
            badge.textContent = `✅ ${d.ai_outline.model} · ${d.ai_storyboard.model}${imgReady ? ' · 🎨GPT Image' : ''}`;
        } else { badge.className = 'config-badge error'; badge.textContent = '❌ API 未配置'; }
    } catch { badge.className = 'config-badge error'; badge.textContent = '⚠ 后端未连接'; }
}

// ==================== 第1步：生成大纲 ====================
async function runOutline(row) {
    const input = row.querySelector('.keywords-input');
    const extra = row.querySelector('.extra-input');
    if (!input.value.trim()) {
        input.style.boxShadow = '0 0 0 2px var(--accent-red)';
        setTimeout(() => input.style.boxShadow = '', 1500);
        input.focus();
        showToast('请输入关键词', 'warning');
        return;
    }

    const btn = row.querySelector('.btn-generate');
    const outlineOutput = row.querySelector('.outline-output');
    const storyOutput = row.querySelector('.story-output');
    const outlineProgress = row.querySelector('.col-outline .progress-bar');

    outlineOutput.innerHTML = '<div class="output-placeholder"><span>📋 AI 正在构思大纲...</span></div>';
    storyOutput.innerHTML = '<div class="output-placeholder"><span>📖 等待大纲生成...</span></div>';
    outlineProgress.classList.remove('hidden');
    outlineProgress.querySelector('.progress-text').textContent = '正在生成故事大纲...';
    btn.disabled = true; btn.textContent = '⏳ 生成中...';

    const rowId = row.dataset.row;
    if (abortControllers.has(rowId)) abortControllers.get(rowId).abort();
    const ctrl = new AbortController();
    abortControllers.set(rowId, ctrl);

    try {
        const r = await fetch('/api/generate-outline', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keywords: input.value.trim(), extra_instructions: extra.value.trim() }),
            signal: ctrl.signal,
        });
        await throwIfNotOk(r);

        const reader = r.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const events = buffer.split('\n\n');
            buffer = events.pop();

            for (const evt of events) {
                const lines = evt.split('\n');
                let eventType = '', data = '';
                for (const line of lines) {
                    if (line.startsWith('event: ')) eventType = line.slice(7);
                    else if (line.startsWith('data: ')) data = line.slice(6);
                }
                if (!eventType || !data) continue;
                const parsed = JSON.parse(data);

                if (eventType === 'start') {
                    row.dataset.runId = String(parsed.run_id);
                    lockRow(row);
                } else if (eventType === 'progress') {
                    outlineProgress.querySelector('.progress-text').textContent = `✍️ 正在构思... (${Math.floor(parsed.content_length / 100)}百字)`;
                } else if (eventType === 'done') {
                    outlineProgress.querySelector('.progress-text').textContent = '✅ 大纲生成完成';
                    setTimeout(() => outlineProgress.classList.add('hidden'), 1000);
                    renderOutlineColumn(outlineOutput, parsed.data, parsed.run_id, row);
                    showToast('大纲生成完成！', 'success');
                } else if (eventType === 'error') {
                    throw new Error(parsed.message);
                }
            }
        }
    } catch (err) {
        outlineProgress.classList.add('hidden');
        if (err.name === 'AbortError') {
            outlineOutput.innerHTML = '<div class="output-placeholder"><span>⏹ 已取消</span></div>';
        } else {
            outlineOutput.innerHTML = `<div class="error-message"><span class="error-icon">❌</span> ${esc(err.message)}</div>`;
            showToast(err.message, 'error');
        }
    } finally {
        btn.disabled = false; btn.textContent = '📝 重新生成';
        abortControllers.delete(rowId);
    }
}

// ==================== 锁定行 ====================
function lockRow(row) {
    row.dataset.locked = 'true';
    const kw = row.querySelector('.keywords-input');
    const ex = row.querySelector('.extra-input');
    kw.readOnly = true; ex.readOnly = true;
    kw.style.opacity = '0.7'; ex.style.opacity = '0.7';
    kw.style.cursor = 'not-allowed'; ex.style.cursor = 'not-allowed';
}

// ==================== 渲染大纲列 ====================
function renderOutlineColumn(container, data, runId, row) {
    let html = '';

    // 角色设定（含图片占位）
    if (data.characters && data.characters.length) {
        html += '<div class="character-card-section"><div class="character-card-title">🎭 人物设定</div><div class="character-card-list">';
        data.characters.forEach(ch => {
            html += `<div class="character-item">
                <div class="character-avatar-placeholder" title="后期接入图片API">
                    <span class="avatar-icon">👤</span>
                    <span class="avatar-hint">待接入</span>
                </div>
                <div class="character-info">
                    <div class="character-name">${esc(ch.name)} <span class="character-role">${esc(ch.role || '')}</span></div>
                    ${ch.age ? `<div class="character-age">年龄：${esc(ch.age)}</div>` : ''}
                    ${ch.personality ? `<div class="character-personality">性格：${esc(ch.personality)}</div>` : ''}
                    ${ch.appearance ? `<div class="character-desc">外貌：${esc(ch.appearance)}</div>` : ''}
                    ${ch.arc ? `<div class="character-arc">发展：${esc(ch.arc)}</div>` : ''}
                </div>
            </div>`;
        });
        html += '</div></div>';
    }

    // 标题和简介
    html += `<div class="outline-title-bar">
        <h3>📋 ${esc(data.title || '故事大纲')}</h3>
        ${data.synopsis ? `<div class="outline-synopsis">${esc(data.synopsis)}</div>` : ''}
    </div>`;

    // 元信息
    html += '<div class="outline-meta">';
    if (data.genre) html += `<span class="meta-tag">🎭 ${esc(data.genre)}</span>`;
    if (data.tone) html += `<span class="meta-tag">✨ ${esc(data.tone)}</span>`;
    if (data.world_setting) html += `<span class="meta-tag">🌍 ${esc(data.world_setting)}</span>`;
    html += '</div>';

    // 核心冲突
    if (data.core_conflict) {
        html += `<div class="outline-conflict"><div class="conflict-title">⚡ 核心冲突</div><div class="conflict-text">${esc(data.core_conflict)}</div></div>`;
    }

    // 剧情节点
    if (data.plot_points && data.plot_points.length) {
        html += '<div class="plot-points"><div class="plot-title">📈 剧情发展</div>';
        data.plot_points.forEach(p => {
            html += `<div class="plot-point"><div class="plot-act">${esc(p.act || '')}</div><div class="plot-point-title">${esc(p.title || '')}</div><div class="plot-desc">${esc(p.description || '')}</div></div>`;
        });
        html += '</div>';
    }

    // 主题
    if (data.themes && data.themes.length) {
        html += '<div class="outline-themes">' + data.themes.map(t => `<span class="theme-tag">${esc(t)}</span>`).join('') + '</div>';
    }

    // 操作按钮
    html += `<div class="btn-group">
        <button class="btn-action primary" onclick="runStory(${runId}, this.closest('.workflow-row'))">📖 生成完整故事</button>
        <button class="btn-action" onclick="copyOutline(${runId})">📋 复制大纲</button>
        <button class="btn-action" onclick="openCharacterView(${runId})">🎭 生成人物三视图</button>
    </div>`;

    container.innerHTML = html;
}

// ==================== 复制大纲 ====================
async function copyOutline(runId) {
    try {
        const r = await fetch(`/api/history/${runId}`);
        const d = await r.json();
        const outline = d.outline_data || '';
        await navigator.clipboard.writeText(outline);
        showToast('大纲已复制到剪贴板', 'success');
    } catch { showToast('复制失败', 'error'); }
}

// ==================== 第2步：生成完整故事 ====================
async function runStory(runId, row) {
    const storyOutput = row.querySelector('.story-output');
    const storyProgress = row.querySelector('.col-story .progress-bar');

    storyOutput.innerHTML = '<div class="output-placeholder"><span>📖 AI 正在创作完整故事...</span></div>';
    storyProgress.classList.remove('hidden');
    storyProgress.querySelector('.progress-text').textContent = '正在生成完整故事（30章）...';
    showToast('开始生成完整故事，可能需要几分钟...', 'info');

    try {
        const r = await fetch(`/api/generate-story?run_id=${runId}`, { method: 'POST' });
        await throwIfNotOk(r);

        const reader = r.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let finalData = null;

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const events = buffer.split('\n\n');
            buffer = events.pop();

            for (const evt of events) {
                const lines = evt.split('\n');
                let eventType = '', data = '';
                for (const line of lines) {
                    if (line.startsWith('event: ')) eventType = line.slice(7);
                    else if (line.startsWith('data: ')) data = line.slice(6);
                }
                if (!eventType || !data) continue;
                const parsed = JSON.parse(data);

                if (eventType === 'progress') {
                    storyProgress.querySelector('.progress-text').textContent = `✍️ ${parsed.message || '生成中...'}`;
                } else if (eventType === 'part_done') {
                    storyProgress.querySelector('.progress-text').textContent = `✍️ 已完成 ${parsed.chapters_count} 章...`;
                } else if (eventType === 'done') {
                    finalData = parsed;
                    storyProgress.querySelector('.progress-text').textContent = `✅ 故事生成完成（${parsed.total}章）`;
                    setTimeout(() => storyProgress.classList.add('hidden'), 1500);
                    showToast(`完整故事生成完成！共${parsed.total}章`, 'success');
                } else if (eventType === 'error') {
                    throw new Error(parsed.message);
                }
            }
        }

        if (finalData) {
            renderStoryColumn(storyOutput, finalData, runId);
            const col = row.querySelector('.col-story');
            if (col) {
                col.classList.add('collapsed');
                setCollapseButtonText(col, true);
            }
        }

    } catch (err) {
        storyProgress.classList.add('hidden');
        storyOutput.innerHTML = `<div class="error-message"><span class="error-icon">❌</span> ${esc(err.message)}</div>`;
        showToast(err.message, 'error');
    }
}

// ==================== 渲染故事列 ====================
function renderStoryColumn(container, data, runId) {
    let html = `<div class="story-title-bar"><h3>📖 ${esc(data.title || '完整故事')}</h3><span class="story-total">${data.total || 0} 章</span></div>`;

    if (data.chapters) {
        data.chapters.forEach((ch, i) => {
            const cleanContent = cleanChapterContent(ch.content || '');
            html += `<div class="chapter-card">
                <div class="chapter-header" onclick="toggleChapter(this.closest('.chapter-card'))"><div><div class="chapter-title">${esc(ch.title || `第${i+1}章`)}</div><div class="chapter-synopsis">${esc(ch.synopsis || '')}</div></div><div class="chapter-actions"><button class="btn-copy-chapter" onclick="event.stopPropagation();copyChapter(${runId}, ${i})">📋 复制</button><span class="chapter-expand">▶</span></div></div>
                <div class="chapter-content"><div class="chapter-text">${md(cleanContent)}</div></div></div>`;
        });
    }

    html += `<div class="btn-group">
        <button class="btn-action" onclick="copyStoryContent(${runId})">📋 复制全文</button>
        <button class="btn-action" onclick="viewNovelPage(${runId})">📄 新页面阅读</button>
        <button class="btn-action" onclick="downloadStory(${runId})">💾 下载 TXT</button>
    </div>`;

    container.innerHTML = html;
}

// ==================== 复制章节 ====================
async function copyChapter(runId, chapterIndex) {
    try {
        const r = await fetch(`/api/history/${runId}`);
        const d = await r.json();
        const story = parseJsonSafe(d.full_story || '{}');
        if (!story) throw new Error('解析失败');
        const chapter = story.chapters[chapterIndex];
        if (chapter) {
            const text = `${chapter.title}\n\n${cleanChapterContent(chapter.content || '')}`;
            await navigator.clipboard.writeText(text);
            showToast(`第${chapterIndex + 1}章已复制`, 'success');
        } else {
            showToast('章节不存在', 'error');
        }
    } catch { showToast('复制失败', 'error'); }
}

async function copyStoryContent(runId) {
    try {
        const r = await fetch(`/api/history/${runId}`);
        const d = await r.json();
        const storyData = parseJsonSafe(d.full_story || '{}');
        if (!storyData || !storyData.chapters) { showToast('暂无故事内容', 'warning'); return; }
        let txt = `${storyData.title || d.keywords}\n\n`;
        storyData.chapters.forEach((ch, i) => {
            txt += `${ch.title || '第' + (i+1) + '章'}\n${cleanChapterContent(ch.content || '')}\n\n`;
        });
        await navigator.clipboard.writeText(txt);
        showToast('全文已复制到剪贴板', 'success');
    } catch { showToast('复制失败', 'error'); }
}

// ==================== 展开/折叠 ====================
function toggleChapter(card) { card.classList.toggle('open'); }
function setCollapseButtonText(col, collapsed) {
    const btn = col.querySelector('.col-collapse-btn');
    if (!btn) return;
    btn.textContent = collapsed ? '扩展' : '缩小';
}
function toggleColCollapse(col) {
    if (!col) return;
    const collapsed = col.classList.toggle('collapsed');
    setCollapseButtonText(col, collapsed);
}

// ==================== 跳转 ====================
function viewNovelPage(runId) { window.open(`/novel/${runId}`, '_blank'); }
function openCharacterView(runId) { window.open(`/characters/${runId}`, '_blank'); }

// ==================== 下载 ====================
async function downloadStory(runId) {
    try {
        const r = await fetch(`/api/history/${runId}`);
        const d = await r.json();
        const story = d.full_story || '';
        if (!story) { showToast('暂无故事内容', 'warning'); return; }
        const storyData = parseJsonSafe(story);
        if (!storyData) { showToast('故事数据解析失败', 'error'); return; }
        let txt = `${storyData.title || d.keywords}\n${'═'.repeat(40)}\n\n`;
        (storyData.chapters || []).forEach((ch, i) => {
            txt += `${ch.title || '第' + (i+1) + '章'}\n${'─'.repeat(30)}\n`;
            if (ch.synopsis) txt += `${ch.synopsis}\n\n`;
            txt += `${cleanChapterContent(ch.content || '')}\n\n`;
        });
        downloadFile(`${storyData.title || '故事'}.txt`, txt);
        showToast('下载已开始', 'success');
    } catch (e) { showToast('下载失败：' + e.message, 'error'); }
}

function downloadFile(name, content) {
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
    a.download = name; a.click();
}

// ==================== 新增/删除行 ====================
function addRow() {
    const container = document.getElementById('workflowContainer');
    const row = document.createElement('div');
    row.className = 'workflow-row';
    row.dataset.row = rowCounter++;
    row.innerHTML = `
        <div class="col col-input">
            <div class="col-header"><span class="col-icon">🔑</span><span>关键词输入</span></div>
            <textarea class="keywords-input" placeholder="输入关键词或故事灵感..." rows="4"></textarea>
            <input type="text" class="extra-input" placeholder="额外要求（可选）" />
            <div class="col-actions">
                <button class="btn-generate" onclick="runOutline(this.closest('.workflow-row'))">📝 生成大纲</button>
                <button class="btn-remove" onclick="event.stopPropagation();removeRow(this.closest('.workflow-row'))">✕</button>
            </div>
        </div>
        <div class="col-connector"><div class="arrow-line"></div><div class="arrow-head">→</div></div>
        <div class="col col-outline">
            <div class="col-header"><span class="col-icon">📋</span><span>故事大纲</span><span class="model-tag">DeepSeek</span><button class="col-collapse-btn" onclick="toggleColCollapse(this.closest('.col'))">缩小</button></div>
            <div class="progress-bar hidden"><div class="progress-track"><div class="progress-fill"></div></div><span class="progress-text">生成中...</span></div>
            <div class="outline-output"><div class="output-placeholder"><span>📋 等待关键词输入...</span></div></div>
        </div>
        <div class="col-connector"><div class="arrow-line"></div><div class="arrow-head">→</div></div>
        <div class="col col-story">
            <div class="col-header"><span class="col-icon">📖</span><span>完整故事</span><span class="model-tag">DeepSeek</span><button class="col-collapse-btn" onclick="toggleColCollapse(this.closest('.col'))">缩小</button></div>
            <div class="progress-bar hidden"><div class="progress-track"><div class="progress-fill"></div></div><span class="progress-text">生成中...</span></div>
            <div class="story-output"><div class="output-placeholder"><span>📖 等待大纲生成...</span></div></div>
        </div>`;
    container.appendChild(row);
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    showToast('已添加新行', 'info');
}

function removeRow(row) {
    if (document.querySelectorAll('.workflow-row').length <= 1) return;
    row.style.animation = 'fadeOut .2s ease forwards';
    setTimeout(() => row.remove(), 200);
}

// ==================== 历史记录 ====================
let historyOpen = false;
let historySearchTimer = null;
function debounceHistorySearch() {
    clearTimeout(historySearchTimer);
    historySearchTimer = setTimeout(loadHistory, 300);
}
function toggleHistory() {
    const panel = document.getElementById('historyPanel');
    historyOpen = !historyOpen;
    if (historyOpen) { panel.classList.remove('hidden'); loadHistory(); } else { panel.classList.add('hidden'); }
}

async function loadHistory() {
    const list = document.getElementById('historyList');
    list.innerHTML = '<div class="history-loading">加载中...</div>';
    const search = document.getElementById('historySearchInput')?.value?.trim() || '';
    const status = document.getElementById('historyStatusFilter')?.value || '';
    const params = new URLSearchParams();
    if (search) params.set('search', search);
    if (status) params.set('status', status);
    try {
        const r = await fetch(`/api/history?${params}`);
        const d = await r.json();
        if (!d.items.length) { list.innerHTML = '<div class="history-empty">暂无记录</div>'; return; }
        const statusMap = {
            'generating_outline': { cls: 'pending', txt: '⏳ 生成大纲中' },
            'outline_done': { cls: 'done', txt: '📝 大纲完成' },
            'generating_story': { cls: 'pending', txt: '⏳ 生成故事中' },
            'story_done': { cls: 'done', txt: '📖 故事完成' },
            'generating_storyboard': { cls: 'pending', txt: '⏳ 生成分镜中' },
            'storyboard_done': { cls: 'done', txt: '🎬 分镜完成' },
            'error': { cls: 'error', txt: '❌ 失败' },
        };
        list.innerHTML = d.items.map(it => {
            const s = statusMap[it.status] || { cls: 'pending', txt: it.status };
            const title = it.outline_title || it.full_story_title || it.novel_title || '';
            return `<div class="history-item" onclick="loadHistoryRow(${it.id})">
                <div class="hi-keywords">${esc(it.keywords)}</div>
                <div class="hi-meta"><span>${it.created_at}</span><span class="hi-status ${s.cls}">${s.txt}</span></div>
                ${title ? `<div style="font-size:.75rem;color:var(--text-secondary);margin-top:3px">📖 ${esc(title)}</div>` : ''}
                <div class="hi-actions"><button onclick="event.stopPropagation();loadHistoryRow(${it.id})">查看</button><button class="btn-del" onclick="event.stopPropagation();deleteHistory(${it.id})">删除</button></div></div>`;
        }).join('');
    } catch (e) { list.innerHTML = '<div class="history-empty">加载失败</div>'; }
}

async function loadHistoryRow(runId) {
    const existingRows = document.querySelectorAll('.workflow-row');
    for (const row of existingRows) {
        if (row.dataset.runId === String(runId)) {
            row.scrollIntoView({ behavior: 'smooth', block: 'center' });
            row.style.boxShadow = '0 0 0 2px var(--accent-ai1)';
            setTimeout(() => row.style.boxShadow = '', 2000);
            if (historyOpen) toggleHistory();
            return;
        }
    }
    try {
        const r = await fetch(`/api/history/${runId}`);
        const d = await r.json();
        addRow();
        const rows = document.querySelectorAll('.workflow-row');
        const row = rows[rows.length - 1];
        row.querySelector('.keywords-input').value = d.keywords;
        row.querySelector('.extra-input').value = d.extra_instructions || '';
        row.dataset.runId = String(runId);
        lockRow(row);

        const outlineOutput = row.querySelector('.outline-output');
        const storyOutput = row.querySelector('.story-output');

        if (d.outline_data) {
            const outlineParsed = parseJsonSafe(d.outline_data);
            if (outlineParsed) {
                renderOutlineColumn(outlineOutput, outlineParsed, runId, row);
            } else {
                // 如果解析失败，当作纯文本或markdown处理
                outlineOutput.innerHTML = `<div class="chapter-text">${md(d.outline_data)}</div>`;
            }
        }

        if (d.full_story) {
            const storyParsed = parseJsonSafe(d.full_story);
            if (storyParsed) {
                renderStoryColumn(storyOutput, { title: d.full_story_title || d.keywords, chapters: storyParsed.chapters || [], total: (storyParsed.chapters || []).length }, runId);
                const storyCol = row.querySelector('.col-story');
                if (storyCol) {
                    storyCol.classList.add('collapsed');
                    setCollapseButtonText(storyCol, true);
                }
            } else {
                // 如果解析失败，当作纯文本处理，模拟章节结构
                const title = d.full_story_title || d.keywords;
                const content = d.full_story;
                // 简单地将内容按章节分割（如果有章节标记）
                const chapters = content.split(/\n\s*第\d+章/).filter(ch => ch.trim()).map((ch, i) => ({
                    title: ch.match(/^(.+?)(?:\n|$)/)?.[1] || `第${i+1}章`,
                    content: ch
                }));
                if (chapters.length === 0) {
                    chapters.push({ title: '完整故事', content: content });
                }
                renderStoryColumn(storyOutput, { title: title, chapters: chapters, total: chapters.length }, runId);
                const storyCol = row.querySelector('.col-story');
                if (storyCol) {
                    storyCol.classList.add('collapsed');
                    setCollapseButtonText(storyCol, true);
                }
            }
        }

        if (historyOpen) toggleHistory();
        showToast('历史记录已加载', 'success');
    } catch (e) { showToast('加载失败：' + e.message, 'error'); }
}

async function deleteHistory(runId) {
    if (!confirm('确定删除？')) return;
    await fetch(`/api/history/${runId}`, { method: 'DELETE' });
    loadHistory();
    showToast('已删除', 'info');
}

// ==================== 自动草稿 ====================
function saveDrafts() {
    const rows = document.querySelectorAll('.workflow-row');
    const drafts = [];
    rows.forEach(row => {
        if (row.dataset.locked === 'true') return;
        const kw = row.querySelector('.keywords-input')?.value || '';
        const ex = row.querySelector('.extra-input')?.value || '';
        if (kw.trim()) drafts.push({ keywords: kw, extra: ex });
    });
    if (drafts.length) localStorage.setItem('ai_workflow_drafts', JSON.stringify(drafts));
}

function restoreDrafts() {
    try {
        const drafts = JSON.parse(localStorage.getItem('ai_workflow_drafts') || '[]');
        if (!drafts.length) return;
        const firstRow = document.querySelector('.workflow-row');
        if (firstRow && drafts[0]) {
            firstRow.querySelector('.keywords-input').value = drafts[0].keywords;
            firstRow.querySelector('.extra-input').value = drafts[0].extra || '';
        }
        for (let i = 1; i < drafts.length; i++) {
            addRow();
            const rows = document.querySelectorAll('.workflow-row');
            const row = rows[rows.length - 1];
            row.querySelector('.keywords-input').value = drafts[i].keywords;
            row.querySelector('.extra-input').value = drafts[i].extra || '';
        }
    } catch {}
}

// ==================== 工具函数 ====================
function esc(t) { const d = document.createElement('div'); d.textContent = t || ''; return d.innerHTML; }
function cleanChapterContent(s) {
    if (!s) return '';
    // 去掉 markdown 代码块包裹
    const m = s.match(/^```(?:json)?\s*([\s\S]*?)```$/);
    let inner = m ? m[1].trim() : s.trim();
    // 如果内部是 JSON 且有 content 字段，提取 content
    try {
        const obj = JSON.parse(inner);
        if (typeof obj === 'string') return obj;
        if (obj.content) return obj.content;
        if (obj.text) return obj.text;
        // 如果是章节对象但没有 content，返回原始字符串
        return inner;
    } catch {}
    return inner;
}
function parseJsonSafe(s) {
    if (!s || typeof s !== 'string') return null;
    try { return JSON.parse(s.trim()); } catch { }
    // 尝试提取JSON代码块
    const patterns = [/\`\`\`json\s*([\s\S]*?)\`\`\`/i, /\`\`\`\s*([\s\S]*?)\`\`\`/];
    for (const pattern of patterns) {
        const m = s.match(pattern);
        if (m) {
            try { return JSON.parse(m[1].trim()); } catch { }
        }
    }
    // 尝试提取大括号内容
    let depth = 0, start = -1;
    for (let i = 0; i < s.length; i++) {
        if (s[i] === '{') {
            if (depth === 0) start = i;
            depth++;
        } else if (s[i] === '}') {
            depth--;
            if (depth === 0 && start !== -1) {
                try { return JSON.parse(s.slice(start, i + 1)); } catch { }
                start = -1;
            }
        }
    }
    return null;
}
function md(t) {
    if (!t) return '';
    let h = t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
        .replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>')
        .replace(/^### (.+)$/gm,'<h3>$1</h3>').replace(/^## (.+)$/gm,'<h2>$1</h2>').replace(/^# (.+)$/gm,'<h1>$1</h1>')
        .replace(/^[\-\*] (.+)$/gm,'<li>$1</li>').replace(/^\d+\. (.+)$/gm,'<li>$1</li>')
        .replace(/(<\/li>\s*<li>)/g,'</li><li>').replace(/((?:<li>.*?<\/li>\s*)+)/g,'<ul>$1</ul>')
        .replace(/\n\s*\n/g,'</p><p>').replace(/\n/g,'<br>');
    h = '<p>'+h+'</p>'; h = h.replace(/<p>\s*<\/p>/g,''); h = h.replace(/<p>(\s*<br>\s*)*<\/p>/g,'');
    return h;
}
