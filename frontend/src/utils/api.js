const BASE_URL = '';
const API_BASE_URL = '/api';

export const getStaticUrl = (path) => {
  if (!path || path === "null" || path === "undefined") return null;
  const normalizedPath = String(path).trim().replace(/\\/g, '/');

  if (normalizedPath.startsWith('http')) return normalizedPath;
  if (normalizedPath.startsWith('data:image')) return normalizedPath;
  if (normalizedPath.startsWith('blob:')) return normalizedPath;

  const base = BASE_URL || '';
  if (normalizedPath.startsWith('/')) return `${base}${normalizedPath}`;
  if (normalizedPath.startsWith('api/')) return `${base}/${normalizedPath}`;
  if (normalizedPath.startsWith('uploads/')) return `${base}/${normalizedPath}`;
  return `${base}/uploads/${normalizedPath}`;
};

const getHeaders = () => {
  const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
  return {
    'Content-Type': 'application/json',
    ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
  };
};

const handleResponse = async (response, endpoint, method) => {
  if (response.status === 401) {
    if (typeof window !== 'undefined') {
      localStorage.removeItem('token');
      localStorage.removeItem('user');
      window.location.href = '/login';
    }
    throw new Error(`Sessão expirada (${response.status}). Faça login novamente.`);
  }

  if (response.status === 403) {
    let detail = "Você não tem permissão para esta operação.";
    try {
      const data = await response.json();
      detail = typeof data?.detail === "string" ? data.detail : detail;
    } catch (_) {}

    const accessBlocked = [
      "Seu acesso expirou",
      "promotora está indisponível",
      "Usuário inativo",
    ].some((message) => detail.includes(message));

    if (accessBlocked && endpoint !== "/auth/login" && typeof window !== "undefined") {
      localStorage.removeItem("token");
      localStorage.removeItem("user");
      sessionStorage.setItem("access_error", detail);
      window.location.href = "/login";
    }
    throw new Error(detail);
  }

  if (!response.ok) {
    let errorDetail = '';
    let hasApiDetail = false;
    const body = await response.text().catch(() => "");
    try {
      const errorData = JSON.parse(body);
      const rawDetail = errorData?.detail ?? errorData?.message;
      if (rawDetail != null && rawDetail !== '') {
        errorDetail = typeof rawDetail === 'object' ? JSON.stringify(rawDetail) : String(rawDetail);
        hasApiDetail = true;
      } else {
        errorDetail = JSON.stringify(errorData);
      }
    } catch (_) {
      // Proxies and load balancers may return HTML or an empty response.
      if (response.status < 500 && body && !/^\s*</.test(body)) errorDetail = body.trim().slice(0, 300);
    }
    const fallback = response.status >= 500 ? "Servidor indisponível ou sem resposta." : "Sem detalhes da API.";
    const error = new Error(`Erro na API [${method}] ${endpoint}: ${response.status} - ${errorDetail || response.statusText || fallback}`);
    error.status = response.status;
    error.hasApiDetail = hasApiDetail;
    console.error(error.message);
    throw error;
  }

  return response.json();
};

export const api = {
  async get(endpoint) {
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    const url = `${API_BASE_URL}${cleanEndpoint}`;
    if (!url || url.includes('undefined')) {
      throw new Error("Configuração de API pendente ou URL inválida");
    }

    try {
      const response = await fetch(url, {
        headers: getHeaders(),
      });
      return await handleResponse(response, endpoint, 'GET');
    } catch (err) {
      if (err.message.includes('Erro na API')) throw err;
      console.error("Network error fetching API:", err);
      throw new Error(`Falha de conexão com o servidor em ${endpoint}. Verifique se o backend está rodando.`);
    }
  },
  async post(endpoint, data, options = {}) {
    const timeoutMs = Number(options.timeout || 0);
    const controller = timeoutMs > 0
      ? new AbortController()
      : null;
    const timeoutId = controller
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;

    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify(data),
        ...(controller ? { signal: controller.signal } : {}),
      });

      if (options.responseType === 'blob' && response.ok) {
        return response.blob();
      }

      return await handleResponse(response, endpoint, 'POST');
    } catch (err) {
      if (err?.name === 'AbortError') {
        throw new Error(
          `Tempo limite excedido ao processar ${endpoint}. Tente novamente.`
        );
      }

      console.error("POST Error:", err);

      // Preserva a mensagem real retornada pelo backend.
      if (err instanceof Error) {
        throw err;
      }

      throw new Error(`Erro ao enviar dados para ${endpoint}.`);
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
    }
  },
  async postFormData(endpoint, formData) {
    try {
      const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
      const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
      
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'POST',
        headers,
        body: formData,
      });

      return await handleResponse(response, endpoint, 'POST');
    } catch (err) {
      console.error("POST FormData Error:", err);

      if (err instanceof Error) {
        throw err;
      }

      throw new Error(`Erro ao enviar arquivo para ${endpoint}.`);
    }
  },
  async put(endpoint, data) {
    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'PUT',
        headers: getHeaders(),
        body: JSON.stringify(data),
      });

      return await handleResponse(response, endpoint, 'PUT');
    } catch (err) {
      if (err.message.includes('Erro na API')) throw err;

      console.error("PUT Error:", err);

      if (err instanceof Error) {
        throw err;
      }

      throw new Error(`Erro ao atualizar dados em ${endpoint}.`);
    }
  },
  async patch(endpoint, data) {
    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'PATCH',
        headers: getHeaders(),
        body: JSON.stringify(data),
      });
      return await handleResponse(response, endpoint, 'PATCH');
    } catch (err) {
      if (err.message.includes('Erro na API')) throw err;
      console.error("PATCH Error:", err);
      throw new Error(`Erro ao atualizar dados em ${endpoint}.`);
    }
  },
  async delete(endpoint) {
    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'DELETE',
        headers: getHeaders(),
      });
      return await handleResponse(response, endpoint, 'DELETE');
    } catch (err) {
      console.error("DELETE Error:", err);
      if (err instanceof Error) throw err;
      throw new Error(`Erro ao deletar em ${endpoint}.`);
    }
  },
  async upload(endpoint, formData) {
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    try {
      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'POST',
        headers: {
          ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
        },
        body: formData,
      });
      return await handleResponse(response, endpoint, 'UPLOAD');
    } catch (err) {
      console.error("UPLOAD Error:", err);

      if (err instanceof Error) {
        throw err;
      }

      throw new Error(`Erro ao enviar arquivo para ${endpoint}.`);
    }
  },
};
