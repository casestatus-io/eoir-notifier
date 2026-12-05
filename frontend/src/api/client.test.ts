import { afterEach, expect, it } from "vitest";
import { withCsrfToken } from "./client";

afterEach(() => {
  // biome-ignore lint/suspicious/noDocumentCookie: jsdom has no Cookie Store
  document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

it("sends the CSRF cookie as a header on POST, not GET", () => {
  // biome-ignore lint/suspicious/noDocumentCookie: jsdom has no Cookie Store
  document.cookie = "csrftoken=abc";
  const post = withCsrfToken(new Request("http://x.test/api/runs/1/cancel", { method: "POST" }));
  expect(post.headers.get("x-csrftoken")).toBe("abc");
  const get = withCsrfToken(new Request("http://x.test/api/runs"));
  expect(get.headers.has("x-csrftoken")).toBe(false);
});
