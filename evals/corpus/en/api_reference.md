# CloudLearn Public API Reference (Evaluation Fixture Document)

Base URL: https://api.cloudlearn.example.com/v1
All requests require a Bearer token obtained via /auth/token.

## Authentication

- POST /auth/token issues an access token valid for 7200 seconds (2 hours).
- Expired or invalid tokens are rejected with HTTP 401 and error code
  AUTH_TOKEN_EXPIRED.

## Rate Limits

- Free tier: 60 requests per minute per API key.
- Pro tier: 600 requests per minute per API key.
- When the limit is exceeded the API returns HTTP 429 with error code
  RATE_LIMITED and a Retry-After header in seconds.

## Pagination

List endpoints accept `page` (1-based) and `page_size` (max 100).
Responses include `total`, `page`, and `items`.

## Errors

Error responses use the shape {"error": {"code": string, "message": string}}.
Validation failures return HTTP 422 with code VALIDATION_FAILED and a
field-level detail map.
