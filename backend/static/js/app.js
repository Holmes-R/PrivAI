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

document.getElementById('logoutBtn')?.addEventListener('click', () => api.logout());
