"""
SpecificationExtractionService:
Provides dynamic category-specific specification templates and normalizes
retrieved specifications + brand-claimed features without fabricating missing values.
"""

CATEGORY_SPEC_TEMPLATES = {
    "smartphones": [
        "Processor", "RAM", "Storage", "Display", "Camera",
        "Battery", "Charging", "Operating System", "Network Support", "IP Rating",
    ],
    "laptops": [
        "Processor", "Graphics Card", "RAM", "Storage", "Display",
        "Battery", "Operating System", "Ports", "Weight",
    ],
    "headphones": [
        "Driver Size", "Bluetooth Version", "Battery Backup",
        "Noise Cancellation", "Charging Time", "Audio Codecs", "Water Resistance",
    ],
    "skincare": [
        "Brand", "Product Range", "Ingredients", "Net Quantity",
        "Skin Type", "Directions for Use", "Safety Warnings",
    ],
    "clothing": [
        "Brand", "Collection", "Fabric Composition", "Fit",
        "Pattern", "Available Sizes", "Care Instructions", "Style Code",
    ],
    "appliances": [
        "Power Consumption", "Capacity", "Energy Rating", "Technology",
        "Dimensions", "Warranty", "Special Features",
    ],
    "food": [
        "Ingredients", "Nutritional Information", "Net Weight",
        "Allergen Information", "Storage Instructions", "Shelf Life",
    ],
}


def resolve_category_spec_hints(category: str) -> list:
    low = (category or "").lower()
    if any(k in low for k in ("headphone", "earbud", "earphone", "audio", "tws", "airdopes")):
        return CATEGORY_SPEC_TEMPLATES["headphones"]
    if any(k in low for k in ("phone", "mobile", "smartphone")):
        return CATEGORY_SPEC_TEMPLATES["smartphones"]
    if any(k in low for k in ("laptop", "notebook", "macbook", "ultrabook")):
        return CATEGORY_SPEC_TEMPLATES["laptops"]
    if any(k in low for k in ("skin", "cosmetic", "beauty", "shampoo", "serum", "cream", "hair")):
        return CATEGORY_SPEC_TEMPLATES["skincare"]
    if any(k in low for k in ("cloth", "apparel", "shirt", "shoe", "sneaker", "footwear", "fashion")):
        return CATEGORY_SPEC_TEMPLATES["clothing"]
    if any(k in low for k in ("appliance", "refrigerator", "washer", "microwave", "ac", "mixer", "vacuum")):
        return CATEGORY_SPEC_TEMPLATES["appliances"]
    if any(k in low for k in ("food", "snack", "beverage", "drink", "grocery", "nutrition")):
        return CATEGORY_SPEC_TEMPLATES["food"]
    return []


def _flatten_spec_value(val) -> str:
    if val is None:
        return ""
    if isinstance(val, list):
        parts = [_flatten_spec_value(x) for x in val]
        return ", ".join(p for p in parts if p)
    if isinstance(val, dict):
        parts = []
        for sub_k, sub_v in val.items():
            fv = _flatten_spec_value(sub_v)
            if fv:
                parts.append(f"{str(sub_k).replace('_', ' ').title()}: {fv}")
        return "; ".join(parts)
    return str(val).strip()


def normalize_specifications(raw_specs) -> dict:
    clean = {}
    if isinstance(raw_specs, dict):
        for k, v in raw_specs.items():
            ks = str(k).replace("_", " ").strip()
            if ks.islower():
                ks = ks.title()
            vs = _flatten_spec_value(v)
            if ks and vs and vs.lower() not in ("unknown", "none", "null"):
                clean[ks] = vs
    elif isinstance(raw_specs, list):
        for item in raw_specs:
            if isinstance(item, dict):
                k = str(item.get("key") or "").replace("_", " ").strip()
                v = _flatten_spec_value(item.get("value"))
                if k and v and v.lower() not in ("unknown", "none", "null"):
                    clean[k] = v
    return clean
