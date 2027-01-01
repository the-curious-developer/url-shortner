# Production deployment checklist

Production will run on **Kubernetes**. `compose.yaml` is only for local development and tests. The Kubernetes manifests are not written yet.

## Kubernetes

- [ ] Run the API as a Deployment using the image's default command: one Uvicorn process per pod, without Gunicorn. Scale by adding pods.
- [ ] Run the click worker as its own Deployment, with `python -m celery -A app.celery_app:celery worker --loglevel=INFO --concurrency=1`.
- [ ] Run `python -m alembic upgrade head` as a Job that finishes before the new API and worker pods start.
- [ ] Put settings in a ConfigMap and passwords and `JWT_SECRET` in a Secret, passed as environment variables.
- [ ] Use `/health` as the API's liveness probe. Add a separate readiness check that includes the database.
- [ ] Set `FORWARDED_ALLOW_IPS` to the Ingress addresses, so Uvicorn trusts the forwarded scheme and short URLs use `https`.
- [ ] Serve the built frontend (`npm run build`) separately. Route `/api` and the short-code paths to the API. If both share a domain, `/` must go to the frontend.
- [ ] Set memory limits that allow for password hashing: up to 2 hashes of 64 MB each at once, on top of the app.
- [ ] Send the containers' JSON logs to CloudWatch.

## MySQL authentication

The local Compose stack sets `MYSQL_ALLOW_PUBLIC_KEY_RETRIEVAL=true` for the API, worker, and migration. This resolves MySQL error 2061 during `caching_sha2_password` authentication. On an unverified connection, the client cannot establish that the retrieved key belongs to the intended server.

- [ ] Do not set `MYSQL_ALLOW_PUBLIC_KEY_RETRIEVAL` in production. The default in `backend/app/config.py` is `false`.
- [ ] Configure verified TLS in `backend/app/database.py` inside `create_database_engine()`. Pass an SSL context with the database CA and hostname verification enabled through `connect_args["ssl"]`. Add a CA path setting in `backend/app/config.py` and mount the CA certificate into all three services. Use a `MYSQL_HOST` that matches the server certificate.
- [ ] Test a fresh connection from each service with key retrieval disabled. Confirm that a wrong CA or hostname causes the connection to fail. Apply the migrations before starting the API and worker.

## Deployment settings

- [ ] Replace the example MySQL and RabbitMQ credentials with production secrets. Supply a stable `JWT_SECRET` shared by all API workers. Keep the MySQL root password out of the application services.
- [ ] Expose only the frontend and API through the HTTPS Ingress.
- [ ] Configure private Redis and RabbitMQ endpoints. Use a TLS-enabled `REDIS_URL` and update `backend/app/celery_app.py` to use AMQPS with certificate verification. Restrict access to the RabbitMQ management interface.
- [ ] Configure the trusted proxy to replace incoming `X-Country-Code` values and forward the public scheme and host. Verify that generated short URLs use the public HTTPS domain.
- [ ] Add a database readiness check alongside the existing process-only `/health` endpoint. Test redirects during Redis and RabbitMQ outages, and monitor dropped click events and failed batches.
