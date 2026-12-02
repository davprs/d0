const variants = {
  static: {
    rendering: "Static",
    modules: { jobs: false, console: false },
    summary: "5 blocks · static frontend · no worker · supply-chain checks",
    profile: `version: 1
project: my-service
frontend:
  framework: angular
  rendering: static
api: flask
database: postgresql
identity: keycloak
edge: nginx
supply_chain:
  scans: trivy
  sbom: true`,
  },
  async: {
    rendering: "SSR",
    modules: { jobs: true, console: false },
    summary: "6 blocks · SSR · background jobs · supply-chain checks",
    profile: `version: 1
project: my-service
frontend:
  framework: angular
  rendering: ssr
api: flask
database: postgresql
identity: keycloak
jobs:
  worker: celery
  broker: redis
  scheduler: beat
edge: nginx
supply_chain:
  scans: trivy
  sbom: true`,
  },
  full: {
    rendering: "SSR",
    modules: { jobs: true, console: true },
    summary: "7 blocks · SSR · jobs + console · supply-chain checks",
    profile: `version: 1
project: my-service
frontend:
  framework: angular
  rendering: ssr
api: flask
database: postgresql
identity: keycloak
jobs:
  worker: celery
  broker: redis
  scheduler: beat
  console: flower
edge: nginx
supply_chain:
  scans: trivy
  sbom: true`,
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
