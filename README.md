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

Orders use two **First In, First Out (FIFO)** lanes per shop: an approved priority lane and a regular lane. Customers cannot grant themselves priority at checkout. Professors, persons with disabilities (PWD), and authorized special guests may apply from Account Settings by selecting a category and uploading supporting proof. The Canteen Manager reviews each application on the **Admit Special Accounts** page; only approved accounts enter the priority lane. Priority orders are processed before regular pending orders, while FIFO is preserved within each lane. Menu items marked **Prep Time Varies** only change the queue message shown to the customer; they do not change queue order.

## Data structures and algorithms implemented

The following are the DSA implementations used by the application code (primarily in `Back_End/service.py`).

| DSA implementation | Where it is used | Purpose |
|---|---|---|
| **Hash Table** | Shops, shop queues, menu items, carts, and each cart's item quantities | Fast key-based lookup and updates using shop IDs, item IDs, or a student-and-shop cart key |
| **Queues (FIFO)** | Priority and regular pending-order queues per shop | Approved special accounts are served first; FIFO is preserved within each lane |
| **Stack (LIFO)** | Cart change history | Supports the cart's Undo action by restoring the most recent previous quantity |
| **Binary Search Tree (BST)** | Order records | Stores orders by order number and provides ordered traversal for order listings |
| **Binary Search** | Sorted in-memory order list | Finds an order by order number without scanning the whole list |
| **Merge Sort** | Shop lists, menu results, cart display lines, and sales/report data | Sorts displayed data by the selected field |

### How priority FIFO order processing works

1. A student requests Professor, PWD, or Special Guest status from Account Settings and uploads a supporting PDF or image.
2. The request remains Pending until the Canteen Manager verifies the document and approves or rejects it.
3. Approval activates priority eligibility and promotes that student's already-pending orders into the priority lane.
4. At checkout, the application assigns approved accounts to the priority lane; all other accounts enter the regular lane. The checkout form cannot set this value.
5. The shop dashboard selects the oldest valid Pending order from the priority lane first. When that lane is empty, it selects from the regular lane.
6. Cancelled or progressed orders are discarded when encountered at the front of a lane (lazy deletion).

The database stores the admission decision and the order's lane assignment so the same ordering is restored when the application restarts.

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
python -m tests.test_special_accounts
python benchmark.py
```

The standalone heap test is not part of the active application DSA test list because the application no longer uses a heap for order scheduling.