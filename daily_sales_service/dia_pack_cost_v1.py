"""Physical per-piece cost of DIA depends on pack composition.

Business-confirmed rules (Toman per actual piece, NOT per whole bundle):
* DI-W-01 (black stripe) on its own: 25,000.
* DI-W-01 within a 2/3 (or larger) pack: 65,000.
* DI-W-02 navy size M: 25,000, including two-packs.
* Every other DIA item: 65,000, regardless of pack size.

This corrects *new* sales cost snapshots. Existing posted sales and
inventory are immutable here; historical cost reconciliation is separate.
"""
from .effective_costs import dated_cost

CATEGORY="شورت زنانه دیا"
STRIPE="DI-W-01"
NAVY="DI-W-02"

def dia_piece_cost(sku,physical_pack_size):
    if sku.get("category")!=CATEGORY:return None
    count=int(physical_pack_size)
    if count<1:raise ValueError("physical_pack_size must be positive")
    code=str(sku.get("code") or "").upper().strip()
    size=str(sku.get("size") or "").upper().strip()
    if code==STRIPE:
        return 25000 if count==1 else 65000
    if code==NAVY and size=="M":
        return 25000
    return 65000

def physical_piece_cost(conn,sku,physical_pack_size,as_of=None):
    special=dia_piece_cost(sku,physical_pack_size)
    return special if special is not None else dated_cost(conn,sku,as_of)

def physical_pack_cost(conn,parts,as_of=None):
    """Calculate the complete cost of one pack from (sku, quantity) pairs.

    No changes to stock or sale rows. The pack size counts physical pieces,
    including multiple pieces of the same SKU.
    """
    entries=[(dict(sku),int(n)) for sku,n in parts]
    if any(n<=0 for _,n in entries):raise ValueError("invalid piece quantity")
    count=sum(n for _,n in entries)
    if count<=0:raise ValueError("empty pack")
    total=0
    for sku,n in entries:
        each=physical_piece_cost(conn,sku,count,as_of)
        if each is None:return None
        total+=each*n
    return total
