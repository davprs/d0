const variants = {
  static: {
    rendering: "Static",
    modules: { jobs: false, storage: false, telemetry: false, analytics: false },
    summary: "5 blocks · static frontend · core service · supply-chain evidence",
    profile: `schemaVersion: 1
d0Version: "<release>"
project: my-service
frontend: angular / static
api: flask
database: postgresql
identity: keycloak
edge: nginx
supply_chain: trivy + sboms`,
  },
  async: {
    rendering: "SSR",
    modules: { jobs: true, storage: false, telemetry: false, analytics: false },
    summary: "6 blocks · SSR · background jobs · optional scheduling",
    profile: `schemaVersion: 1
d0Version: "<release>"
project: my-service
frontend: angular / ssr
api: flask
database: postgresql
identity: keycloak
jobs: celery + redis
edge: nginx
supply_chain: trivy + sboms`,
  },
  full: {
    rendering: "SSR",
    modules: { jobs: true, storage: true, telemetry: true, analytics: true },
    summary: "9 blocks · SSR · jobs + S3 · telemetry + consent-first analytics",
    profile: `schemaVersion: 1
d0Version: "<release>"
project: my-service
frontend: angular / ssr
api: flask
database: postgresql
identity: keycloak
jobs: celery + redis
storage: s3 / silo
telemetry: prometheus + grafana
analytics: matomo / opt-in
edge: nginx
backups: restic
supply_chain: trivy + sboms`,
  },
};

const variantOrder = Object.keys(variants);
const pickerButtons = [...document.querySelectorAll("[data-variant]")];
const remixButton = document.querySelector("#remix-button");
const profileCode = document.querySelector("#profile-code");
const variantSummary = document.querySelector("#variant-summary");
const renderingLabels = [...document.querySelectorAll("[data-rendering]")];
let activeVariant = "full";

function setVariant(name) {
  const variant = variants[name];
  if (!variant) return;

  activeVariant = name;

  for (const button of pickerButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.variant === name));
  }

  for (const [module, visible] of Object.entries(variant.modules)) {
    const block = document.querySelector(`[data-module="${module}"]`);
    if (!block) continue;

    block.hidden = !visible;
    if (visible && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      block.style.animation = "none";
      requestAnimationFrame(() => {
        block.style.animation = "";
      });
    }
  }

  for (const label of renderingLabels) {
    label.textContent = variant.rendering;
  }

  profileCode.textContent = variant.profile;
  variantSummary.textContent = variant.summary;
}

for (const button of pickerButtons) {
  button.addEventListener("click", () => setVariant(button.dataset.variant));
}

remixButton.addEventListener("click", () => {
  const nextIndex = (variantOrder.indexOf(activeVariant) + 1) % variantOrder.length;
  setVariant(variantOrder[nextIndex]);
});
