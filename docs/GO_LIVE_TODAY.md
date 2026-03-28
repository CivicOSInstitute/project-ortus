# ORTUS Go Live Today Checklist

## 1) Configure runtime env

```bash
cd ops/runtime
cp ortus-api.env.example ortus-api.env
```

Set required secrets in `ortus-api.env`:
- `ORTUS_API_KEY`
- `ORTUS_API_KEY_ROLES`
- provider keys you plan to use (for example `MINIMAX_API_KEY`)

## 2) Start canonical deployment target (Docker Compose)

```bash
cd /path/to/project-ortus
docker compose -f ops/runtime/ortus-api.docker-compose.yml --profile api-permissive up -d --build
```

Optional strict profile:
```bash
docker compose -f ops/runtime/ortus-api.docker-compose.yml --profile api-strict up -d --build
```

## 3) Verify service health

```bash
docker compose -f ops/runtime/ortus-api.docker-compose.yml ps
curl http://127.0.0.1:8877/health
```

## 4) Run smoke and platform checks

```bash
python3 scripts/p1_praesidium_smoke.py
python3 scripts/check_platform.py
```

## 5) Validate runtime env

```bash
python3 scripts/validate_runtime_env.py
```

If strict validation is required:
```bash
python3 scripts/validate_runtime_env.py --strict
```

## Pass criteria
- API containers healthy
- `/health` responds with 200
- smoke test passes
- platform check returns 0 issues
- runtime env validator has no RED findings for required keys
