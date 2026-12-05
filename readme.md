 # YTB-FIND

**Discover YouTube opportunities through data-driven content research.**

YTB-FIND is an early-stage application designed to help independent
content creators discover promising YouTube niches, identify
high-performing videos, and uncover emerging content opportunities.

## Project Overview

Finding profitable and underserved YouTube niches often requires
hours of manual research and expensive analytics tools.

YTB-FIND aims to simplify this process by centralizing video
discovery, performance analysis, and niche research within
a single application.

## Application Preview

![YTB-FIND Dashboard](./Capture.PNG)

## Core Objectives

- Discover promising and underserved YouTube niches.
- Identify outperforming videos (outliers).
- Analyze video and channel performance.
- Discover emerging content trends.
- Identify recurring patterns in successful videos.
- Reduce the time spent on manual content research.
- Make YouTube analytics more accessible to independent creators.

## Technology Stack

- Python — Core application and analytics engine
- CustomTkinter — Desktop graphical user interface
- YouTube Data API v3 — Video and channel data retrieval
- Pandas — Data processing and analysis
- SQLite — Local data caching
- OpenPyXL — Excel data export
- Pillow — Video thumbnail processing
- Multithreading — Background task execution


## Installation

### Prerequisites

- Python 3.10 or later (recommended)
- Git
- A YouTube Data API v3 key

### 1. Clone the repository

```bash
git clone https://github.com/Bnzrr/YTB-FIND.git
cd YTB-FIND
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure the YouTube API

1. Visit https://console.cloud.google.com/
2. Create a new Google Cloud project.
3. Enable the YouTube Data API v3.
4. Create an API key in the Credentials section.
5. Restrict the API key to the YouTube Data API v3.

### 4. Launch the application

```bash
python youtube_analytics.py
```

Enter your YouTube API key in the application interface
and start exploring YouTube videos and niches.

### Security

Never share your personal API key or commit it
to a public GitHub repository.

### API Usage

The application is subject to YouTube Data API quotas.
Large-scale searches may consume a significant portion
of the available daily quota.


## Target Audience

- Independent YouTube creators
- Faceless YouTube channel operators
- Content strategists
- Digital marketing professionals
- Small content production teams

## Development Roadmap — 2027

### January — Stability and reliability
- [ ] Improve error handling.
- [ ] Optimize YouTube API quota consumption.
- [ ] Introduce automated tests.

### February — Advanced video analytics
- [ ] Improve outlier detection algorithms.
- [ ] Develop video performance scoring.
- [ ] Introduce advanced search filters.

### March — Niche discovery
- [ ] Implement niche opportunity scoring.
- [ ] Develop competition analysis.
- [ ] Improve emerging trend detection.

### April — AI-powered features
- [ ] Introduce AI-assisted content analysis.
- [ ] Identify patterns in high-performing videos.
- [ ] Generate actionable content insights.

### May — User experience
- [ ] Improve dashboard design and usability.
- [ ] Introduce advanced data visualization.
- [ ] Improve Excel export capabilities.

### June — Community and distribution
- [ ] Release standalone Windows executables.
- [ ] Publish comprehensive user documentation.
- [ ] Collect and implement community feedback.
- [ ] Publish the first stable release (v1.0).

## Long-Term Vision

Build a free, sustainable, community-driven alternative
to expensive YouTube research and analytics platforms.

## Project Status

YTB-FIND is currently in early development.

The project was initiated before its public release on GitHub.
Its long-term objective is to become an accessible,
community-driven alternative to expensive YouTube research tools.

## Contributing

Feedback, feature suggestions, bug reports, and contributions
are welcome.

Feel free to open an issue to discuss potential improvements
or report unexpected behavior.

## Vision

YTB-FIND aims to democratize access to YouTube content intelligence
by providing independent creators with the tools they need
to make informed, data-driven decisions.

The ultimate goal is to make advanced content research accessible
regardless of a creator's budget or technical expertise.

