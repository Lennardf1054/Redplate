# Redplate: Real-Time Food Ordering and Administrative Control Portal

CpE 411 Data Structures and Algorithms final project, Group 9, Batangas State University.

## Run it

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 for the customer portal and http://127.0.0.1:5000/admin/login for staff.

The SQLite database is created automatically. Existing database records are retained when the application is updated.

## How the system works

Students sign in, browse canteen shops, add menu items to their carts, and place orders. Each shop has its own menu, stock, staff accounts, and order queue. Shop staff update orders through Pending, Preparing, Ready, and Served. The customer portal refreshes order and stock information without requiring a full page reload.

Orders use **First In, First Out (FIFO)**. The customer-controlled priority option has been removed, so customers cannot jump ahead by marking an order urgent. Menu items marked **Prep Time Varies** only change the queue message shown to the customer; they do not change the order's FIFO position or the shop's processing sequence.

## Data structures and algorithms implemented

The following are the DSA implementations used by the application code (primarily in `Back_End/service.py`).

| DSA implementation | Where it is used | Purpose |
|---|---|---|
| **Hash Table** | Shops, shop queues, menu items, carts, and each cart's item quantities | Fast key-based lookup and updates using shop IDs, item IDs, or a student-and-shop cart key |
| **Queue (FIFO)** | One pending-order queue per shop | Preserves arrival order; the oldest pending order is selected first |
| **Stack (LIFO)** | Cart change history | Supports the cart's Undo action by restoring the most recent previous quantity |
| **Binary Search Tree (BST)** | Order records | Stores orders by order number and provides ordered traversal for order listings |
| **Binary Search** | Sorted in-memory order list | Finds an order by order number without scanning the whole list |
| **Merge Sort** | Shop lists, menu results, cart display lines, and sales/report data | Sorts displayed data by the selected field |

### How FIFO order processing works

1. When checkout succeeds, the order receives a shop-specific queue number.
2. Its order number is added to that shop's Queue.
3. The shop dashboard asks for the next pending order at the front of the Queue.
4. If an order at the front has already been cancelled or moved out of Pending, it is discarded when encountered. This is lazy deletion; it avoids removing an item from the middle of the Queue.
5. The next valid pending order is therefore the earliest still-pending order in that shop.

The database keeps a legacy priority column for compatibility with existing records, but the application no longer uses a priority queue or lets customers set priority. Existing pending orders are loaded into the FIFO queue in their original order.

### Algorithms used only for benchmarking

`benchmark.py` compares **Linear Search** and **Bubble Sort** with the implemented search/sort algorithms. They are benchmark comparison algorithms, not the application's production order-processing path.

### Not currently used by the application

A Min-Heap implementation and its standalone test file remain in the repository, but the ordering workflow no longer imports or uses the heap. It was previously used for the customer-controlled urgent-order lane, which has now been removed.

## Tests and benchmark

Run these from the project folder:

```bash
python -m tests.test_queue
python -m tests.test_stack
python -m tests.test_hash_table
python -m tests.test_bst
python -m tests.test_algorithms
python -m tests.test_database
python -m tests.test_service
python -m tests.test_app
python benchmark.py
```

The standalone heap test is not part of the active application DSA test list because the application no longer uses a heap for order scheduling.