import { getCsrfHeaderName, getCsrfToken } from "litestar-vite-plugin/helpers";
import { client } from "./gen/client.gen";

const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

/** Send the CSRF token on unsafe requests. */
export function withCsrfToken(request: Request): Request {
  const token = getCsrfToken();
  if (!SAFE.has(request.method) && token) request.headers.set(getCsrfHeaderName(), token);
  return request;
}

export function configureClient(baseUrl = "/"): void {
  client.setConfig({ baseUrl });
  if (!client.interceptors.request.exists(withCsrfToken)) client.interceptors.request.use(withCsrfToken);
}
