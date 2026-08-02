# Expense Relay

Receives an unwrapped Pub/Sub expense JSON body and calls the existing Agent Runtime through the ADK-supported `async_stream_query` interface.

## Local setup

```bash
cd submission_relay
uv sync
```

Required environment variables:

```bash
export GOOGLE_CLOUD_PROJECT=my-project-deploy-504203
export GOOGLE_CLOUD_LOCATION=us-west1
export AGENT_RUNTIME_ID=1878537606287851520
```

Run locally:

```bash
uv run uvicorn main:app --host 127.0.0.1 --port 8080
```

Test with the same raw JSON that Pub/Sub delivers with `--push-no-wrapper`:

```bash
curl -i http://127.0.0.1:8080/pubsub -H "Content-Type: application/json" -d '{"amount":250,"submitter":"alice@company.com","category":"travel","description":"NYC Flight Tickets","date":"2026-04-12"}'
```

## Cloud Run deployment

```bash
gcloud run deploy expense-relay --source . --project=my-project-deploy-504203 --region=us-west1 --no-allow-unauthenticated --set-env-vars "GOOGLE_CLOUD_PROJECT=my-project-deploy-504203,GOOGLE_CLOUD_LOCATION=us-west1,AGENT_RUNTIME_ID=1878537606287851520"
```

Grant the relay runtime service account `roles/aiplatform.user`. Grant the Pub/Sub push identity `roles/run.invoker` on `expense-relay`.

## Update the Pub/Sub push subscription

After deployment, replace `RELAY_URL` with the Cloud Run URL:

```bash
gcloud pubsub subscriptions modify-push-config expense-reports-push --project=my-project-deploy-504203 --push-endpoint="RELAY_URL/pubsub" --push-auth-service-account="pubsub-invoker@my-project-deploy-504203.iam.gserviceaccount.com" --push-no-wrapper
```

The relay turns raw expense JSON into the supported chat message and invokes `async_stream_query`. The Agent Runtime creates the Session Service entry, and the existing Manager Dashboard discovers its `RequestInput` interrupt.
