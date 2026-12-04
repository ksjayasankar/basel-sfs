# 1. Challenge Overview

## Challenge Title

SFS Product Knowledge Assistant -
Trusted answers from technical product documentation

## Sector / Domain

Manufacturing / Fastening Systems / Technical Product Knowledge

## Summary (2-sentences)

Build an Apertus-based assistant that answers product and standards-related questions from SFS technical documents, with verifiable source references. 
Demonstrate reliable retrieval across PDF, Word and Excel files in a standalone, sovereign-deployment hackathon prototype; enterprise integrations are not required.

## Context and Background

SFS has collected 8.25 GB of publicly available product documentation: 938 files organised into 173 folders/subfolders. The challenge is to turn this document collection into reliable, source-supported answers to product and standards-related questions

## Problem Description

Relevant product information is distributed across technical documents. The challenge is to retrieve the right evidence and produce clear, traceable answers without inventing information when evidence is missing or ambiguous across different source of data.

## Main Objective

Demonstrate an end-to-end assistant that answers representative product questions, supports product comparisons, identifies products using the same material and provides multilingual answers. For every answer, it identifies its supporting sources and clearly signals uncertainty or insufficient evidence. Deliver a standalone two-day prototype, not a production enterprise integration.

# 2. Resources, Tools & Support

## Datasets (type, format, access)

PDF, Word, Excel and PowerPoint documents plus video transcripts: 819 files, 1.05 GB (zip), download: https://we.tl/t-kNrVE1Boqb4Vxx0g (valid until 10 Dec 2026). Personal and commercial data are blacked out; see DISCLAIMER_READ_FIRST.txt in the zip. 
Participants receive question-and-answer datasets for development and testing in this repository: `practice_set/SFS_training_set_10.xlsx` and `practice_set/SFS_test_set_5.xlsx` (golden answers and sources included). SFS will bring a separate validation question-and-answer dataset that will not be shared with participants before the event.

## Available APIs & Services

The dataset access will be provided through dedicated cloud storage and will be shared during the initialisation session. 
No SFS enterprise APIs or access to SharePoint, Teams or Databricks will be provided for the hackathon. 

## Supporting Materials

Product documents, development/test question-and-answer datasets and evaluation instructions. 
A separate validation dataset will support independent assessment.

# 3. Technical Preferences

## Preferred Programming Languages / Frameworks

No preferred programming language or framework. Teams may choose tools suited to their solution and the event requirements.

## Recommended Platforms

No SFS platform preference, subject to the event’s deployment requirements. The ability to test the solution later on SFS’s Databricks platform is desirable but not a requirement.

## Specific AI Models

Apertus 70B 1.5

## Model Sources

Apertus v1.5 (8B or 70B) from Hugging Face (huggingface.co/swiss-ai), accessed via the CSCS / Keera Gateway.

Check the specific model requirements here:
https://hackapertus.notion.site/zurich-challenges-model-requirements

# 4. Outputs & Evaluation

## Expected Outputs

- Working prototype
- Source code in a public Git repository based on template: https://github.com/HackApertus/basel-sfs
- Technical report (max. 6 pages, pdf): incl. setup/deployment guide, architecture and dependency documentation; evaluation results
- Short demo video (max. 2 min)
- Pitch deck (max. 10 slides, pdf)

Note: Publish only materials cleared for public release.

## Success Criteria

Assess answer correctness, source-reference accuracy, appropriate handling of uncertainty and response time using the separate validation dataset. 
Development/test datasets will support iteration; quantitative targets tbd.

## Evaluation Criteria

1) Answer quality and traceability (i.e. source-reference accuracy)
2) Robust document handling
3) Usability of the solution
4) Reproducibility and sovereign deployability
5) Feasibility of future SFS integration.

# 5. Ethics & Compliance

## Ethical Guidelines

Use approved data only; make uncertainty explicit; avoid unsupported technical claims; require human verification before engineering or safety-relevant use.

## Legal & Compliance Requirements

This is an experimental hackathon prototype, not a planned SFS product release. Solutions should be designed to comply with applicable laws and regulations, including EU AI Act requirements where applicable, and incorporate transparency, traceability and human oversight from the outset. Respect source-document and software licences and clarify publication obligations with organisers.
