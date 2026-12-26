output "url" {
  value = "https://${var.domain_name}/"
}

output "table_name" {
  value = aws_dynamodb_table.this.name
}
