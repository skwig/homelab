set default-list := true
set working-directory := "iac"

export ARM_RESOURCE_PROVIDER_REGISTRATIONS := "none"

plan:
    tofu init -input=false -lockfile=readonly
    umask 077 && tofu plan -input=false -lock-timeout=60s -out=homelab.tfplan

apply:
    tofu apply -lock-timeout=60s homelab.tfplan
