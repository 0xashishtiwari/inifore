/**
 * Name of the HttpOnly cookie that holds the backend JWT. Set and read
 * only by server code (BFF route handlers / Server Components / proxy);
 * client JavaScript can neither read nor write it. Kept in its own
 * dependency-free module so the proxy can import it safely.
 */
export const AUTH_COOKIE_NAME = "access_token";
