.DEFAULT_GOAL := help
SHELL         := /bin/bash

# ---------------------------------------------------------------------------
# Environment selection — override with: make <target> ENV=production
# ---------------------------------------------------------------------------
ENV ?= sandbox

# Load generated Makefile variables from config (TF_BUCKET, TF_VARFILE, TF_PLANFILE).
# Falls back to ENV-derived defaults if .env.mk has not been generated yet.
-include .env.mk
TF_BUCKET   ?= tfstate-$(ENV)
TF_VARFILE  ?= $(ENV).tfvars
TF_PLANFILE ?= $(ENV).tfplan

TF_DIR := terraform

.PHONY: help configure init validate fmt lint plan apply destroy \
        loop-teardown loop-store loop-secrets \
        examples verify-all collect-all ansible-lint ansible-env ansible-check \
        bootstrap-state docs-gen update upload-artifacts

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------------------
# Configuration — single source of truth
# ---------------------------------------------------------------------------

configure: ## Generate tfvars, inventory, and envrc from config/$(ENV).yml + component manifests
	python3 scripts/generate-configs.py $(ENV)

examples: ## Assemble config/*.yml.example from example-core skeletons + component fragments
	python3 scripts/generate-configs.py --examples

# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

# Tier-1 machine gate: per-component behavioral verify (queries the live daemon,
# not its config). Components are discovered from components/ (+ .local overlay);
# no hand-maintained list. ENV selects the inventory + config (default sandbox).

verify-all: ## Run every enabled component's verify.sh (hard exit 0/1; disabled components skip)
	bash scripts/verify/verify-all.sh $(ENV)

verify-%: ## Verify one component: make verify-<component>  (e.g. verify-pki)
	@dir=$$(test -d components/$* && echo components/$* || echo components.local/$*); \
	test -f $$dir/verify.sh || { echo "no verify.sh for component '$*'"; exit 1; }; \
	bash $$dir/verify.sh

collect-all: ## Run every enabled component's collect.sh (Tier-2 raw state dumps)
	bash scripts/collect/collect-all.sh

collect-%: ## Collect one component's raw state: make collect-<component>
	@dir=$$(test -d components/$* && echo components/$* || echo components.local/$*); \
	test -f $$dir/collect.sh || { echo "no collect.sh for component '$*'"; exit 1; }; \
	bash $$dir/collect.sh

# ---------------------------------------------------------------------------
# Terraform
# ---------------------------------------------------------------------------

init: ## Initialize Terraform backend for $(ENV) (use -reconfigure to switch environments)
	@_mkenv=$$(grep -E '^ENV\s*:?=' .env.mk 2>/dev/null | head -1 | sed 's/.*:*=\s*//' | tr -d '[:space:]'); \
	if [ -n "$$_mkenv" ] && [ "$$_mkenv" != "$(ENV)" ]; then \
		echo "ERROR: .env.mk records ENV=$$_mkenv but you requested ENV=$(ENV)."; \
		echo "  TF_BUCKET is bound from .env.mk at parse time, so 'make init' would"; \
		echo "  initialise the WRONG state bucket ($(TF_BUCKET))."; \
		echo "  Run 'make configure ENV=$(ENV)' first to realign .env.mk."; \
		exit 1; \
	fi
	cd $(TF_DIR) && terraform init -reconfigure \
		-backend-config="bucket=$(TF_BUCKET)" \
		-backend-config="access_key=$$S3_ACCESS_KEY" \
		-backend-config="secret_key=$$S3_SECRET_KEY" \
		-backend-config="endpoints={s3=\"$$S3_ENDPOINT\"}"

validate: ## terraform validate
	cd $(TF_DIR) && terraform validate

fmt: ## terraform fmt (recursive)
	cd $(TF_DIR) && terraform fmt -recursive

lint: ## terraform fmt check + tflint + ansible-lint (core + components)
	cd $(TF_DIR) && terraform fmt -check -recursive
	cd $(TF_DIR) && tflint
	ANSIBLE_CONFIG=ansible/ansible.cfg ansible-lint ansible/playbooks/ components/

plan: configure ## Terraform plan for $(ENV) — saves $(ENV).tfplan (regenerates configs first)
	cd $(TF_DIR) && terraform plan -var-file=$(TF_VARFILE) -out=$(TF_PLANFILE)
	@if [ "$(ENV)" != "sandbox" ]; then \
		echo ""; \
		echo "=========================================================="; \
		echo " PRODUCTION PLAN SAVED: $(TF_DIR)/$(TF_PLANFILE)"; \
		echo " Hand this file to the operator for review and apply."; \
		echo " DO NOT run 'terraform apply' from the agent host."; \
		echo " Run 'make init' to switch back to sandbox when done."; \
		echo "=========================================================="; \
	fi

apply: ## Terraform apply $(ENV).tfplan (plan file required)
	@if [ ! -f $(TF_DIR)/$(TF_PLANFILE) ]; then \
		echo "ERROR: No plan file at $(TF_DIR)/$(TF_PLANFILE). Run 'make plan' first."; exit 1; \
	fi
	cd $(TF_DIR) && terraform apply $(TF_PLANFILE)
	@bash scripts/save-state-copy.sh $(ENV)

destroy: configure ## Terraform destroy for $(ENV) via a destroy plan file (never run bare destroy)
	cd $(TF_DIR) && terraform plan -destroy -var-file=$(TF_VARFILE) -out=$(TF_PLANFILE)
	cd $(TF_DIR) && terraform apply $(TF_PLANFILE)

# ---------------------------------------------------------------------------
# Verification loop (sandbox only) — destroy→rebuild harness
# ---------------------------------------------------------------------------

loop-teardown: ## API sweep: delete all sandbox-pool members incl. the state store (sandbox only)
	bash scripts/loop/teardown.sh $(ENV)

loop-store: ## Recreate the state store LXC via the Proxmox API (sandbox only)
	bash scripts/loop/recreate-store.sh $(ENV)

loop-secrets: ## Generate any missing loop secrets (passphrases/keys) into .envrc
	bash scripts/loop/gen-secrets.sh $(ENV)

# ---------------------------------------------------------------------------
# Ansible
# ---------------------------------------------------------------------------

update: ## Upgrade packages host by host, with checks (HOST=<name> for one, REBOOT=1 to reboot where needed)
	python3 scripts/update.py $(if $(filter 1,$(REBOOT)),--reboot) $(ENV) $(HOST)

upload-artifacts: ## Put the pinned files of every component into the Nexus raw repos (skips files already there)
	cd ansible && ansible-playbook -i inventory/ $(patsubst %,../%,$(wildcard components/*/upload-artifacts.yml components.local/*/upload-artifacts.yml))

ansible-lint: ## Lint core playbooks + every component playbook
	ANSIBLE_CONFIG=ansible/ansible.cfg ansible-lint ansible/playbooks/ components/

ansible-env: ## Run the common baseline (site.yml) against all hosts
	cd ansible && ansible-playbook -i inventory/ playbooks/site.yml

ansible-check: ## Dry-run the common baseline against all hosts
	cd ansible && ansible-playbook -i inventory/ playbooks/site.yml --check

ansible-%: ## Deploy one component: make ansible-<component>  (e.g. ansible-pki)
	@dir=$$(test -d components/$* && echo components/$* || echo components.local/$*); \
	test -f $$dir/playbook.yml || { echo "no playbook.yml for component '$*'"; exit 1; }; \
	cd ansible && ansible-playbook -i inventory/ ../$$dir/playbook.yml

# ---------------------------------------------------------------------------
# Bootstrap (one-time)
# ---------------------------------------------------------------------------

bootstrap-state: ## Create the state bucket and its scoped key for $(ENV) (safe to re-run)
	@test -n "$(STATE_STORE)" || { echo "ERROR: STATE_STORE not set. Run 'make configure ENV=$(ENV)' first."; exit 1; }
	bash $$(ls -d components/$(STATE_STORE) components.local/$(STATE_STORE) 2>/dev/null | head -1)/bootstrap.sh $(ENV)

# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------

docs-gen: ## Regenerate terraform-docs for all modules
	terraform-docs markdown terraform/modules/proxmox-vm      > terraform/modules/proxmox-vm/README.md
	terraform-docs markdown terraform/modules/proxmox-lxc     > terraform/modules/proxmox-lxc/README.md
	terraform-docs markdown terraform/modules/proxmox-network > terraform/modules/proxmox-network/README.md
