// Remove credentials left by the previous browser client after an upgrade.
try {
    for (const key of ['access_token', 'refresh_token']) localStorage.removeItem(key);
} catch {
    // Storage can be disabled. Session authentication only uses cookies.
}

const api = {
    async request(url, method = 'GET', body = null) {
        const headers = {Accept: 'application/json'};
        const options = {method, headers, mode: 'same-origin', credentials: 'same-origin'};
        if (method !== 'GET') {
            headers['X-CSRFToken'] = document.querySelector('meta[name="csrf-token"]').content;
        }
        if (body instanceof FormData) {
            options.body = body;
        } else if (body !== null) {
            headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(body);
        }

        let response;
        try {
            response = await fetch(url, options);
        } catch {
            showAlert('Network error. Check your connection and try again.', 'danger');
            return null;
        }
        if (response.status === 204) return true;
        const data = await response.json().catch(() => null);
        if (response.ok && data !== null) return data;

        const expired = response.status === 401 && url !== '/auth/session/login/';
        let message = data?.detail || (data && Object.values(data).flat().join(', '));
        if (response.status === 401) {
            message = url === '/auth/session/login/' ? 'Invalid email or password.'
                : 'Your session has expired. Sign in again.';
        } else if (response.status === 403 && data?.outcome !== 'policy_denied') {
            message = 'Permission denied. Reload the page and try again.';
        } else if (response.status === 429) {
            message = 'Too many login attempts. Please try again later.';
        }
        showAlert(message || 'The server could not complete the request.', 'danger', expired);
        return null;
    },

    generate(url, params = {}, control = 'cloudMode') {
        const mode = document.getElementById(control)?.checked ? 'cloud' : 'local';
        return this.request(url, 'POST', {...params, mode});
    },

    login(email, password) {
        return this.request('/auth/session/login/', 'POST', {email, password});
    },
    register(first_name, last_name, email, password) {
        return this.request('/auth/session/register/', 'POST', {first_name, last_name, email, password});
    },
    async logout() {
        if (await this.request('/auth/session/logout/', 'POST')) window.location.assign('/');
    }
};
