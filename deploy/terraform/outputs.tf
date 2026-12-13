output "vpc_id" {
  value       = aws_vpc.main.id
  description = "Provisioned VPC ID."
}

output "private_subnet_ids" {
  value       = aws_subnet.private[*].id
  description = "Private subnet IDs for RDS, Redis, and workloads."
}

output "postgres_endpoint" {
  value       = aws_db_instance.postgres.endpoint
  description = "Managed PostgreSQL 16 endpoint."
}

output "redis_endpoint" {
  value       = aws_elasticache_replication_group.redis.primary_endpoint_address
  description = "Managed Redis 7 primary endpoint."
}

output "oidc_secret_arn" {
  value       = aws_secretsmanager_secret.oidc_erp.arn
  description = "Secrets Manager ARN for OIDC/ERP credentials."
}
