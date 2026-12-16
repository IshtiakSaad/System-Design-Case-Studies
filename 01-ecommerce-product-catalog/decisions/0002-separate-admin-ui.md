# 0002. Give the owner a separate admin UI over the shared backend

- **Status:** Accepted
- **Date:** 2026-12-12

## Context

The owner needs screens customers never see: add, edit and delete forms. These could live in the customer frontend
behind a login, or in their own service.

## Considered options

1. **One combined frontend** with admin pages behind a login. Simplest; what an early-stage startup would usually do.
2. **Separate admin UI**, calling the same backend.

## Decision

Separate admin UI, shared backend, for three reasons:

1. **Different representation.** Admin screens show and edit things customers never see.
2. **No tangling.** A bug in the edit form cannot take down the shop window.
3. **Smaller attack surface.** Admin API calls are not shipped in code every visitor downloads.

## Consequences

- One more service to deploy. It serves one user, so it runs on one server with an auto-scaling minimum of 1 for
  availability.
- The split is **not** the security control. Anyone can call the backend's write endpoints directly with `curl`.
  The backend must check admin rights on every write request.
- **Revisit when** the team is small enough that two deployables cost more than they protect; merging later is easy.
