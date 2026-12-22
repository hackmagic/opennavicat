# Tutorial 1: AI Analysis of an E-commerce Database → Generating Reports

**Goal:** Connect to a MySQL e-commerce database, query sales data in natural language, and have the AI generate an analysis report.

---

## 1. Add a Database Connection

```bash
opennavicat conn add \
  --name ecommerce \
  --host localhost \
  --port 3306 \
  --user root \
  --password mypassword \
  --database shop
```

Test the connection:
```bash
opennavicat conn open ecommerce
```

## 2. Natural-Language Querying with AI

```bash
# See which tables exist
opennavicat ai ask "list all tables in the database"

# Analyze sales trends
opennavicat query nl "show me monthly revenue for 2026, grouped by month"

# Find high-value customers
opennavicat query nl "top 10 customers by total spending with their email and city"

# Identify slow-moving products
opennavicat ai ask "which products have zero sales in the last 90 days"
```

## 3. AI Optimization of Slow Queries

```bash
# Suppose a slow query was found
opennavicat ai optimize "SELECT * FROM orders o JOIN customers c ON o.customer_id = c.id WHERE YEAR(o.created_at) = 2026"
```

## 4. Automated Analysis with the Agent

```bash
opennavicat ai agent "analyze the sales data and find: 1) which product category generates most revenue 2) the average order value by month 3) customer retention rate" --db shop
```

## 5. Export Analysis Results

```bash
# Export the report as CSV
opennavicat data export --query "SELECT DATE_FORMAT(created_at, '%Y-%m') as month, SUM(total) as revenue FROM orders GROUP BY month ORDER BY month" --format csv > monthly_revenue.csv
```

## 6. Visualization in the GUI

```bash
opennavicat gui
```

In the GUI:
1. Browser on the left → select the `ecommerce` connection
2. Open the `orders` table to view the data
3. Click the AI Assistant button and type "show me monthly revenue as a bar chart"
4. Configure the chart in the BI Dashboard tab

---

## Outcome

You have just completed a full AI-driven database analysis workflow:

- ✅ Natural language → SQL (no complex queries to write by hand)
- ✅ AI performance optimization
- ✅ Agent multi-step reasoning analysis
- ✅ Data export + GUI visualization
