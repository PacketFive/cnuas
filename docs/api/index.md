# REST API Reference (Swagger UI)

The interactive Swagger UI below is generated from the live `cnuas-api` OpenAPI
schema, so it always matches the shipped service. Use it to browse every
endpoint, expand request and response schemas, and read parameter details.

!!! tip "Try it against a running service"
    The **Try it out** buttons issue real requests. Point them at a running
    Cnuas API by starting the service (`cnuas api --host 0.0.0.0 --port 8080`)
    and setting the server URL at the top of the panel. When browsing these docs
    statically, use it as a schema reference.

Prefer a three-pane reading layout? See the [ReDoc reference](redoc.md). The raw
schema is available at [`openapi.json`](openapi.json).

<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css" />
<div id="swagger-ui" style="margin-top:1rem;"></div>
<script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js" charset="UTF-8"></script>
<script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-standalone-preset.js" charset="UTF-8"></script>
<script>
  window.addEventListener("load", function () {
    window.ui = SwaggerUIBundle({
      url: "openapi.json",
      dom_id: "#swagger-ui",
      deepLinking: true,
      docExpansion: "list",
      defaultModelsExpandDepth: 1,
      tryItOutEnabled: true,
      presets: [
        SwaggerUIBundle.presets.apis,
        SwaggerUIStandalonePreset
      ],
      layout: "BaseLayout"
    });
  });
</script>
