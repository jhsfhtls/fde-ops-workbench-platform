variable "project_name" {
  type        = string
  description = "Short project identifier for resource naming."
  default     = "fde-workbench"
}

variable "environment" {
  type        = string
  description = "Deployment environment (dev, staging, prod)."
  default     = "staging"
}

variable "vpc_cidr" {
  type        = string
  description = "VPC IPv4 CIDR block."
  default     = "10.42.0.0/16"
}

variable "availability_zones" {
  type        = list(string)
  description = "Availability zones for private subnets."
  default     = ["us-east-1a", "us-east-1b"]
}

variable "db_instance_class" {
  type        = string
  description = "RDS PostgreSQL instance class."
  default     = "db.t4g.medium"
}

variable "redis_node_type" {
  type        = string
  description = "ElastiCache Redis node type."
  default     = "cache.t4g.small"
}
