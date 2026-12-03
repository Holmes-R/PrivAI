function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function showAlert(message, type = 'info', signIn = false) {
    const alert = element('div', `alert alert-${type} alert-dismissible fade show`, message);
    if (signIn) {
        const link = element('a', 'ms-2', 'Sign in');
        link.href = '/login/';
        alert.append(link);
    }
    const close = element('button', 'btn-close');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close');
    close.addEventListener('click', () => alert.remove());
    alert.append(close);
    document.getElementById('alerts').append(alert);
    setTimeout(() => alert.remove(), 8000);
}

function renderSuggestions(container, questions, onSelect) {
    container.replaceChildren(...questions.map(question => {
        const button = element('button', 'btn btn-outline-secondary btn-sm rounded-pill suggest-btn', question);
        button.addEventListener('click', () => onSelect(question));
        return button;
    }));
}

// Only construct approved formatting nodes. Parser-provided HTML, attributes,
// URLs and language classes are never copied into the browser DOM.
const markdown = window.markdownit('zero').enable([
    'heading', 'lheading', 'paragraph', 'list', 'blockquote', 'emphasis',
    'backticks', 'fence', 'code', 'newline', 'hr', 'escape',
]);
const formattingTags = new Set(['p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'ul', 'ol', 'li', 'em', 'strong', 'blockquote']);

function renderAnswer(target, value) {
    const fragment = document.createDocumentFragment();
    function appendTokens(parent, tokens) {
        const stack = [parent];
        for (const token of tokens) {
            const current = stack[stack.length - 1];
            if (token.type === 'inline') {
                appendTokens(current, token.children);
            } else if (formattingTags.has(token.tag) && token.nesting === 1) {
                const node = document.createElement(token.tag);
                current.append(node);
                stack.push(node);
            } else if (formattingTags.has(token.tag) && token.nesting === -1) {
                stack.pop();
            } else if (token.type === 'fence' || token.type === 'code_block') {
                const pre = document.createElement('pre');
                pre.append(element('code', '', token.content));
                current.append(pre);
            } else if (token.type === 'code_inline') {
                current.append(element('code', '', token.content));
            } else if (token.type === 'hardbreak' || token.type === 'hr') {
                current.append(document.createElement(token.type === 'hr' ? 'hr' : 'br'));
            } else {
                current.append(document.createTextNode(token.type === 'softbreak' ? '\n' : token.content));
            }
        }
    }
    appendTokens(fragment, markdown.parse(String(value), {}));
    target.replaceChildren(fragment);
}

function citationMeta(source) {
    const parts = [];
    if (source.page !== null && source.page !== undefined) parts.push(`Page ${source.page}`);
    if (source.section) parts.push(source.section);
    if (source.status && source.status !== 'available') parts.push(source.status);
    return parts.join(' · ');
}

function renderCitations(container, sources, reportUrl) {
    const list = Array.isArray(sources) ? sources : [];
    if (list.length === 0) {
        container.replaceChildren(element('p', 'text-muted small mb-0', 'No source references were returned.'));
        return;
    }
    container.replaceChildren(...list.map(source => {
        const card = element('div', 'col-md-6 glass-panel p-3 rounded-4 citation-card');
        const heading = element('div', 'd-flex justify-content-between align-items-start gap-2');
        heading.append(element('strong', 'text-primary', source.title || 'Source'));
        const meta = citationMeta(source);
        if (meta) heading.append(element('small', 'text-muted text-end', meta));
        card.append(heading);
        if (source.excerpt) {
            card.append(element('p', 'small text-muted mt-2 mb-2', source.excerpt));
        }
        if (source.status === 'superseded' || source.status === 'removed') {
            card.append(element('small', 'text-warning', 'This source is no longer available.'));
        } else if (source.open_url) {
            const button = element('button', 'btn btn-sm btn-outline-primary rounded-pill', 'Open source');
            button.type = 'button';
            button.addEventListener('click', () => openSource(source.open_url));
            card.append(button);
        }
        if (reportUrl && source.chunk_id) {
            const button = element('button', 'btn btn-sm btn-outline-secondary', 'Report outdated answer');
            button.type = 'button';
            button.addEventListener('click', async () => {
                const reason = window.prompt('What is outdated? Document reviewers will see this question and your reason.');
                if (reason && await api.request(reportUrl, 'POST', {chunk_id: source.chunk_id, reason})) {
                    button.disabled = true;
                    button.textContent = 'Reported for review';
                }
            });
            card.append(button);
        }
        return card;
    }));
}

async function openSource(url) {
    const data = await api.request(url);
    if (data) showSourcePassage(data);
}

function showSourcePassage(data) {
    let modal = document.getElementById('sourcePassageModal');
    if (!modal) {
        modal = document.createElement('div');
        modal.className = 'modal fade';
        modal.id = 'sourcePassageModal';
        modal.tabIndex = -1;
        modal.setAttribute('aria-hidden', 'true');
        const dialog = element('div', 'modal-dialog modal-lg modal-dialog-scrollable');
        const content = element('div', 'modal-content rounded-4');
        const header = element('div', 'modal-header');
        const title = element('h5', 'modal-title');
        const close = element('button', 'btn-close');
        close.type = 'button';
        close.setAttribute('data-bs-dismiss', 'modal');
        close.setAttribute('aria-label', 'Close');
        header.append(title, close);
        const body = element('div', 'modal-body');
        body.append(
            element('p', 'text-muted small source-meta mb-2'),
            element('div', 'source-excerpt')
        );
        body.lastChild.style.whiteSpace = 'pre-wrap';
        content.append(header, body);
        dialog.append(content);
        modal.append(dialog);
        document.body.append(modal);
    }
    modal.querySelector('.modal-title').textContent = data.title || 'Source';
    const parts = [];
    if (data.page) parts.push(`Page ${data.page}`);
    if (data.section) parts.push(data.section);
    modal.querySelector('.source-meta').textContent = parts.join(' · ');
    modal.querySelector('.source-excerpt').textContent = data.excerpt || '';
    bootstrap.Modal.getOrCreateInstance(modal).show();
}

document.getElementById('logoutBtn')?.addEventListener('click', () => api.logout());
