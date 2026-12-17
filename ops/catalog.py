"""Shared vocabulary for fake product titles. Used by the data generator and by the
offline AI stand-in. (Real Claude does not use this file; it reads the title itself.)"""

VOCAB = {
    # fashion
    "Dresses": ["Midi Dress", "Wrap Dress", "Slip Dress", "Maxi Dress", "Shirt Dress"],
    "Tops": ["Linen Shirt", "Cotton Tee", "Silk Blouse", "Knit Top", "Tank Top"],
    "Pants": ["Wide Leg Trousers", "Cargo Pants", "Straight Jeans", "Linen Pants", "Chinos"],
    "Outerwear": ["Trench Coat", "Denim Jacket", "Puffer Jacket", "Blazer", "Rain Jacket"],
    "Shoes": ["Leather Loafers", "Canvas Sneakers", "Block Heel Sandals", "Ankle Boots", "Slides"],
    "Accessories": ["Tote Bag", "Silk Scarf", "Leather Belt", "Bucket Hat", "Crossbody Bag"],
    # home
    "Bedding": ["Linen Duvet Cover", "Cotton Sheet Set", "Pillowcase Pair", "Quilted Throw", "Bamboo Pillow"],
    "Kitchen": ["Cast Iron Skillet", "Chef Knife", "Ceramic Mixing Bowl", "Glass Storage Jar", "Wooden Cutting Board"],
    "Decor": ["Ceramic Vase", "Wall Mirror", "Woven Basket", "Photo Frame", "Scented Candle"],
    "Lighting": ["Table Lamp", "Pendant Light", "Floor Lamp", "LED Strip", "Desk Lamp"],
    "Storage": ["Shoe Rack", "Storage Box", "Wardrobe Organiser", "Wall Shelf", "Laundry Hamper"],
    "Bath": ["Bath Towel", "Shower Curtain", "Bath Mat", "Soap Dispenser", "Towel Rail"],
    # beauty
    "Skincare": ["Vitamin C Serum", "Gel Moisturiser", "Foaming Cleanser", "Sunscreen SPF50", "Toner"],
    "Makeup": ["Matte Lipstick", "Cushion Foundation", "Mascara", "Brow Pencil", "Blush Palette"],
    "Haircare": ["Repair Shampoo", "Hair Mask", "Leave-in Conditioner", "Scalp Serum", "Hair Oil"],
    "Fragrance": ["Eau de Parfum", "Body Mist", "Solid Perfume", "Rollerball Scent", "Eau de Toilette"],
    "Bodycare": ["Body Lotion", "Shower Gel", "Body Scrub", "Hand Cream", "Body Butter"],
    "Tools": ["Makeup Brush Set", "Beauty Sponge", "Jade Roller", "Eyelash Curler", "Tweezers"],
}

ADJECTIVES = ["Classic", "Everyday", "Premium", "Essential", "Signature", "Soft", "Natural",
              "Modern", "Minimal", "Relaxed", "Organic", "Lightweight"]
COLOURS = ["Black", "Ivory", "Sage", "Navy", "Sand", "Rose", "Charcoal", "Olive", "Clear", "White"]
