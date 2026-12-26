terraform {
  required_version = ">= 1.10"

  # Local state by design: one-day app, deployed by hand, destroyed after the event.
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.8"
    }
  }
}

provider "aws" {
  profile = var.aws_profile
  region  = var.region

  default_tags {
    tags = {
      Project   = local.name
      ManagedBy = "terraform"
      Repo      = "brycewade/bar-golf"
    }
  }
}
