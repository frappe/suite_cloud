# Suite Cloud API

Suite Cloud exposes one REST API over Frappe's v2 method endpoint. The **tenant API** lets a Suite Tenant's site read its profile and mail settings, change its title and contact email, and send Suite's emails. The mail directory API, with domains, accounts, groups, mailing lists and reports, is in Mailroom.

| Page | Covers |
| --- | --- |
| [Tenant](tenant.md) | `ping`, `get_mail_settings`, `update_tenant_profile` |
| [Email](email.md) | `send_email`: Suite's emails, such as invites and password resets, from Suite Cloud's templates |
| [Signup](signup.md) | The public signup that creates a tenant and its hosted site |

## Base URL

Every method lives at `https://<suite-cloud>/api/v2/method/suite_cloud.api.<module>.<method>`. The pages name each method by its module path, for example `tenant.ping`.

## Authentication

A tenant authenticates with its id, the name of its Suite Tenant record, and the secret an operator issued with **Rotate Secret**. It sends one header on every request:

```http
Authorization: Tenant <id>:<secret>
```

Suite Cloud checks the secret against the Suite Tenant record, so the request runs as the tenant's owner and every method acts only on that tenant's documents. The credentials are accepted only on the tenant API's own URLs; on any other URL they are refused with a 401, so the owner's own permissions are never reachable with the secret. Anything that belongs to another tenant is reported as not found (404), never as forbidden.

When the Suite Tenant lists allowed IP addresses, only requests from those addresses may use its secret. A request from elsewhere gets a 403 with the type `TenantAddressError`, and Suite Cloud logs it for the operators. A secret copied out of a tenant's configuration is worthless anywhere else.

An operator with the System Manager role may call the tenant API from the desk or a script on behalf of a tenant. The tenant is named by the `tenant` parameter or the `X-Suite-Tenant` header.

## Verbs

The HTTP verb follows the method name. A request with another verb gets a 403.

| Name starts with | Verb | Meaning |
| --- | --- | --- |
| `list_`, `get_`, `check_`, `ping` | GET | Reads; nothing changes |
| `create_` and other actions | POST | Creates an object or runs an action |
| `update_` | PATCH | Changes the fields passed; omitted fields stay as they are |
| `set_` | PUT | Replaces one value or one whole set |
| `delete_`, `remove_` | DELETE | Removes an object |

## Parameters

Parameters travel as JSON. A write sends a JSON body with `Content-Type: application/json`. A GET sends its parameters in the query string.

Booleans accept `true`, `false`, `1` and `0`.

## Responses

A successful call answers `{"data": <result>}`. A create answers 201, a delete 204 with no body, everything else 200.

Timestamps are ISO 8601 in UTC, for example `2026-03-04T05:06:07+00:00`.

## Errors

An error answers `{"errors": [{"type": "<exception>", "message": "<text>"}]}` with the HTTP status below. The entry carries nothing else, except the traceback as `exception` on a developer bench. The type tells a client what happened. The message is a plain sentence for the admin who made the change: it says what to do next.

| Status | Type | Meaning |
| --- | --- | --- |
| 400 | `InvalidInputError` | A required parameter left out, or a value the API could not parse: for example a recipient that is not one email address |
| 401 | `AuthenticationError` | The id or secret is wrong, or the tenant is disabled; the request is rejected before the tenant API runs |
| 401 | `TenantAuthError` | The caller is logged in but is no tenant: a session without credentials, or an operator naming an unknown tenant |
| 403 | `PermissionError` | No credentials at all, a verb that does not match the method, or a caller without the role |
| 403 | `TenantSuspendedError` | The tenant is suspended or archived |
| 403 | `TenantAddressError` | The request did not come from one of the tenant's allowed addresses |
| 404 | `DoesNotExistError` | The object does not exist, or belongs to another tenant |
| 422 | `ValidationError` | Suite Cloud refused the change |
| 422 | `MailNotConfiguredError` | The tenant has no Mail Tenant yet, so there are no mail settings |
| 429 | `TooManyRequestsError` | The tenant made more than 300 requests in the current minute |

## Rate limit

Each tenant may make 300 requests per minute, counted in fixed one-minute windows. Refusals count too. Failed authentication attempts are paced per source address the same way.
