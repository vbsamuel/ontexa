# OnTexa UI/UX Design System

**Design Philosophy**: PostHog-inspired elegant canvas experience with data-focused workbench

---

## 🎨 Design Principles

### 1. **Professional Elegance**
- Clean, minimalist interface
- Subtle glassmorphism effects
- Smooth animations and transitions
- Muted color palette with accent highlights

### 2. **Data-First Canvas**
- Information hierarchy optimized for data discovery
- Clear separation of input (workbench) and output (canvas)
- Real-time pipeline visualization
- Progressive disclosure of complexity

### 3. **Crafted Typography**
- **Primary Font**: Space Grotesk (modern, readable)
- **Monospace**: IBM Plex Mono (data, technical elements)
- Careful use of weight and sizing for hierarchy

---

## 🎭 Visual Elements

### Color Palette

```css
--ink:           #0b1220  /* Primary text */
--muted:         #6b7485  /* Secondary text */
--surface:       rgba(255, 255, 255, 0.9)   /* Topbar */
--panel:         rgba(255, 255, 255, 0.74)  /* Cards */
--accent:        #f7b42c  /* Primary actions */
--accent-strong: #e98b12  /* Hover states */
--ocean:         #154a8b  /* Secondary accent */
--mint:          #2dd4bf  /* Status indicators */
```

### Background
- Gradient base: Soft blues (#e7edf7 → #b9c8e6)
- Animated orbs: Floating color spheres with blur
- Creates depth without distraction

### Glass Panels
- Semi-transparent backgrounds
- Backdrop blur (20px)
- Soft shadows for elevation
- Subtle borders with white highlights

---

## 📐 Layout Structure

### Two-Column Canvas

```
┌─────────────────────────────────────────────────────┐
│ Topbar (Brand + Live Pipelines + Actions)          │
├──────────────┬──────────────────────────────────────┤
│              │                                      │
│  Workbench   │         Data Canvas                 │
│  (480px)     │         (Flexible)                  │
│              │                                      │
│  - Search    │  - Session Info                     │
│  - Chips     │  - Status Cards                     │
│  - Pipeline  │  - Results Stream                   │
│  - Status    │                                      │
│              │                                      │
└──────────────┴──────────────────────────────────────┘
```

**Responsive Breakpoints:**
- Desktop (>1200px): Two columns
- Tablet (768-1200px): Single column
- Mobile (<768px): Stacked, compact

---

## 🧩 Components

### 1. Topbar
**Purpose**: Brand identity + global actions

**Elements**:
- 🧬 Brand mark with "OnTexa" title
- Subtitle: "Datahog workbench for biomedical discovery"
- Live pipeline indicator (pulsing dot)
- Action buttons (Schedule sweep)

**Style**:
- Fixed height, full-width
- Glass surface with subtle border
- z-index: 10 (above content)

---

### 2. Workbench Panel (Left)

#### 2a. Search Form
**Purpose**: Primary input for queries

**Elements**:
- Label: "Prompt"
- Textarea (3 rows)
- Actions: "Run discovery" (primary) + "Save to vault" (ghost)

**Style**:
- Glass panel with 16px border radius
- Focused state: Accent border + glow
- Disabled state: 50% opacity

#### 2b. Quick Prompts (Chips)
**Purpose**: Example queries for quick testing

**Examples**:
- "Neurodegeneration datasets with MRI + genetics"
- "Single-cell atlases for lung fibrosis"
- "Parkinson biomarkers across cohorts"
- "ALS clinical trials + omics overlap"

**Style**:
- Pill-shaped buttons (20px radius)
- White background with subtle border
- Hover: Lift + accent border
- Click: Populates search textarea

#### 2c. Pipeline Visualization
**Purpose**: Show agent workflow status

**Steps**:
1. 01 SearchAgent
2. 02 RankingAgent
3. 03 SynthesisAgent

**States**:
- Inactive: Muted gray
- Active: Accent gradient + glow
- Font: IBM Plex Mono (technical feel)

#### 2d. Status Cards
**Purpose**: System status overview

**Metrics**:
- Queue: "2 running · 7 staged"
- Signal: "High-confidence hits prioritized"

**Style**:
- 2-column grid
- Glass panels
- Uppercase labels

---

### 3. Data Canvas (Right)

#### 3a. Canvas Header
**Purpose**: Canvas status indicator

**Elements**:
- Title: "Data Canvas"
- Meta: "Ready" / "Synthesizing"

#### 3b. Session Info Cards
**Purpose**: Current execution metadata

**Metrics**:
- Session ID: First 8 chars of UUID
- Status: success / running / idle
- Agents: List of active agents

**Layout**: 3-column grid

#### 3c. Results Stream
**Purpose**: Display workflow results

**States**:
- **Empty**: 
  - Centered text
  - Muted instructions
  - Minimum height: 300px

- **Active**:
  - JSON view (syntax highlighting potential)
  - Scrollable (max 600px)
  - Monospace font
  - Subtle background

**Style**:
- Flex container (fills remaining space)
- Header with step count
- Body with overflow auto

---

## ✨ Micro-Interactions

### Animations

1. **Background Orbs**
   - Float animation (20s loop)
   - Scale + translate variations
   - Staggered delays for organic movement

2. **Signal Dot**
   - Pulse animation (2s loop)
   - Opacity + scale changes
   - Indicates live connection

3. **Button Hovers**
   - Primary: Lift (-2px) + shadow increase
   - Ghost: Background fade in
   - Chips: Lift + border accent
   - Duration: 0.2s ease

4. **Focus States**
   - Textarea: Border color + shadow ring
   - Smooth 0.2s transition

---

## 🚀 Performance Optimizations

### CSS Best Practices
- Hardware-accelerated animations (transform, opacity)
- Backdrop blur isolated to panels
- Fixed background orbs (no repaints)
- Efficient selectors

### Loading States
- Button text changes: "Run discovery" → "Orchestrating..."
- Canvas meta updates: "Ready" → "Synthesizing"
- Disabled state on inputs during execution

---

## 📱 Responsive Behavior

### Desktop (>1200px)
- Full two-column layout
- Maximum width: 1800px
- Centered on viewport

### Tablet (768-1200px)
- Single column (workbench above canvas)
- Canvas grid: 2 columns instead of 3
- Reduced padding

### Mobile (<768px)
- Single column, stacked
- Status cards: 1 column
- Canvas grid: 1 column
- Reduced top bar padding

---

## 🎯 Design Inspirations

**PostHog**: 
- Glass panels with blur
- Muted professional palette
- Data-first hierarchy

**Linear**: 
- Clean typography
- Smooth animations
- Subtle depth

**Vercel**: 
- Minimalist approach
- Clear information architecture
- Technical monospace accents

---

## 🛠️ Technical Implementation

### File Structure
```
src/
├── index.css         # Complete design system
├── App.jsx          # Component structure
└── main.jsx         # React entry
```

### CSS Architecture
- Design tokens (CSS variables)
- Component-based sections
- Responsive utilities
- Animation keyframes

### Font Loading
```css
@import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');
```

---

## 📊 Component Hierarchy

```
App
├── Background Orbs (3)
├── Topbar
│   ├── Brand (logo + title)
│   └── Actions (signal + buttons)
└── Layout (2-column grid)
    ├── Workbench
    │   ├── Search Form
    │   ├── Quick Prompts
    │   ├── Pipeline Steps
    │   └── Status Cards
    └── Canvas
        ├── Session Cards
        └── Results Stream
```

---

## 🎨 Future Enhancements

### Short Term
- [ ] Dataset cards (replace JSON view)
- [ ] Loading skeleton states
- [ ] Toast notifications
- [ ] Dark mode toggle

### Medium Term
- [ ] Graph visualization (Cytoscape.js)
- [ ] Interactive pipeline editor
- [ ] Real-time streaming results
- [ ] Saved query vault

### Long Term
- [ ] Collaborative workspaces
- [ ] Custom theming
- [ ] Advanced filtering UI
- [ ] Export visualizations

---

**Design Status**: ✅ Production Ready  
**Last Updated**: 2026-01-10  
**Designer**: AI-Assisted UX (PostHog-inspired)
