variable "aws_profile" {
  description = "AWS CLI profile used to deploy."
  type        = string
  default     = "cytben"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "domain_name" {
  description = "Public hostname for the app."
  type        = string
  default     = "bargolf.hawkeyes.org"
}

variable "zone_name" {
  description = "Existing public Route 53 hosted zone that domain_name lives in."
  type        = string
  default     = "hawkeyes.org"
}

variable "lock_minutes" {
  description = "Minutes after the round moves on before a hole locks for players."
  type        = number
  default     = 10
}

variable "waf_rate_limit" {
  description = "Requests per IP per 5 minutes before WAF blocks. A whole group on one bar's Wi-Fi shares an IP, so keep this generous."
  type        = number
  default     = 3000
}

locals {
  name = "bar-golf"
}
