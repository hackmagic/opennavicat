# Model Designer Module Detailed Design

> Module: model_designer/

## 1. Feature Description

Aiming to match Navicat Data Modeler, it provides visual ER diagram design, supporting forward engineering (model→database) and reverse engineering (database→model).

## 2. Core Features

| Feature | Description |
|------|------|
| ER diagram drawing | Visually create entities/tables, attributes/columns, relations/foreign keys |
| Forward engineering | After the model design is complete → generate DDL → deploy to the database |
| Reverse engineering | Load the Schema from an existing database → generate the ER diagram |
| Model conversion | Conceptual model → logical model → physical model |
| Data dictionary | Generate a PDF document with table/column/index/foreign key descriptions |

## 3. Data Structures

```python
class ModelEntity:
    """Entity/table in the ER diagram"""
    name: str
    columns: list[ModelColumn]
    color: str
    position: (x, y)  # Canvas position

class ModelColumn:
    name: str
    data_type: str
    is_primary_key: bool
    is_foreign_key: bool
    nullable: bool
    default: Any
    comment: str

class ModelRelation:
    """Relation between entities"""
    from_entity: str
    from_column: str
    to_entity: str
    to_column: str
    relation_type: "1:1" | "1:N" | "M:N"
```

## 4. UI Design

```
┌─────────────────────────────────────────────────────────┐
│  Model: [SalesDB]                                       │
├─────────────────────────────────────────────────────────┤
│  ┌────────────────────────────────────────────────┐     │
│  │                                                │     │
│  │   ┌──────────┐            ┌──────────┐        │     │
│  │   │ Customers│━━━━━━━━━━▶│  Orders  │        │     │
│  │   │──────────│ 1:N       │──────────│        │     │
│  │   │ id (PK)  │           │ id (PK)  │        │     │
│  │   │ name     │           │ cust_id  │        │     │
│  │   │ email    │           │ total    │        │     │
│  │   │ phone    │           │ date     │        │     │
│  │   └──────────┘           └──────────┘        │     │
│  │                                    │         │     │
│  │                                    │ 1:N     │     │
│  │                                    ▼         │     │
│  │                              ┌──────────┐    │     │
│  │                              │ OrderItems│   │     │
│  │                              │──────────│    │     │
│  │                              │ id (PK)  │    │     │
│  │                              │ order_id  │    │     │
│  │                              │ product   │    │     │
│  │                              │ qty       │    │     │
│  │                              └──────────┘    │     │
│  └────────────────────────────────────────────────┘     │
├─────────────────────────────────────────────────────────┤
│  [Add Entity] [Add Relation] [Forward Engineer] [Export]│
└─────────────────────────────────────────────────────────┘
```

## 5. Implementation Technologies

- **Canvas**: QGraphicsScene + QGraphicsView
- **Entity rendering**: QGraphicsItem (rounded rectangles + column list)
- **Relation rendering**: QGraphicsPathItem (bezier curve connectors)
- **Drag & drop**: Entities are draggable, and connection lines update automatically
- **Export**: ReportLab or WeasyPrint to generate the PDF data dictionary
