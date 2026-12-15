# Public Harness configuration example

`configuration.example.json` is a sanitized, illustrative settings example. It is not a copy of the private deployment configuration and is not a turnkey deployment file. Its model identifier is a placeholder; choose a model or inference profile available in your account and Region.

To configure a deployment, create or bind the Harness and Gateway using the included infrastructure templates, then provide the resulting Harness and Gateway ARNs and the required Shopify secret ARN through deployment parameters and runtime configuration. Supply the Shopify development-store domain as `SHOPIFY_SHOP_DOMAIN`; replace `your-store.myshopify.com` in the sanitized source copy with a store you control. Do not place secret values, customer data, account credentials or deployed resource identifiers in source control. Public API settings are shown in `frontend/.env.production.example`.

The example uses a 120-second timeout as a local candidate value. Historical deployment evidence records 110 seconds; this file does not assert that the candidate was deployed. Review the templates and service quotas in your own account before any deployment.