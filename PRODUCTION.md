# Production deployment checklist

## MySQL authentication

The local Compose stack sets `MYSQL_ALLOW_PUBLIC_KEY_RETRIEVAL=true` for the API, worker, and migration. This resolves MySQL error 2061 during `caching_sha2_password` authentication. On an unverified connection, the client cannot establish that the retrieved key belongs to the intended server.

- [ ] In the production deployment, remove the override from the shared `x-app` settings in `compose.yaml` or set it to `false`. The default in `backend/app/config.py` is already `false`.
- [ ] Configure verified TLS in `backend/app/database.py` inside `create_database_engine()`. Pass an SSL context with the database CA and hostname verification enabled through `connect_args["ssl"]`. Add a CA path setting in `backend/app/config.py` and mount the CA certificate into all three services. Use a `MYSQL_HOST` that matches the server certificate.
- [ ] Test a fresh connection from each service with key retrieval disabled. Confirm that a wrong CA or hostname causes the connection to fail. Run `python -m alembic upgrade head` from `backend/` once before starting the API and worker.

## Deployment settings

- [ ] Replace the example MySQL and RabbitMQ credentials with production secrets. Supply a stable `JWT_SECRET` shared by all API workers. Keep the MySQL root password out of the application services.
- [ ] Run the API with the image's default command, which starts Gunicorn with Uvicorn workers. Set `WEB_CONCURRENCY` to choose the worker count. Remove the Uvicorn `command` override from the `api` service if you deploy with `compose.yaml`. Expose only the API through the HTTPS proxy.
- [ ] Configure private Redis and RabbitMQ endpoints. Use a TLS-enabled `REDIS_URL` and update `backend/app/celery_app.py` to use AMQPS with certificate verification. Restrict access to the RabbitMQ management interface.
- [ ] Configure the trusted proxy to replace incoming `X-Country-Code` values and forward the public scheme and host. Verify that generated short URLs use the public HTTPS domain.
- [ ] Add a database readiness check alongside the existing process-only `/health` endpoint. Test redirects during Redis and RabbitMQ outages, and monitor dropped click events and failed batches.
