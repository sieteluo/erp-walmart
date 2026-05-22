CONTENT_FIELDS = ("title", "bullets", "description")

FIELD_STATUS_COLUMNS = tuple(f"{field}_status" for field in CONTENT_FIELDS)

VALID_STATUSES = {"pending", "generated", "edited", "approved", "failed"}

FACTORY_CONTENT_FIELD_MAP = {
    "source_title": "产品名称",
    "source_description": "产品描述",
}

FACTORY_BULLET_COLUMNS = tuple(f"产品特点{i}" for i in range(1, 11))

TEMPLATE_EXPORT_MAP = {
    "final_title": "Product Name",
    "final_bullets": "Key Features",
    "final_description": "Long Description",
}
