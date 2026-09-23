"""The subject domains a Head of Department can cover, and how each is recognised.

A fixed list rather than free text, on purpose. Routing matches a document to a
Head of Department through the domain they both carry, and "AI/ML", "Machine
Learning" and "Artificial Intelligence" typed by three different people would be
three domains that never meet. The Internal Team extends this list in code, where a
new domain arrives with the words that recognise it.

Each domain carries:

* a **label** people read;
* a **description**, the text a sentence encoder compares a document with when one
  is loaded (``src/routing/classify.py``);
* **keywords**: phrases that, printed on a certificate or a patent, point at the
  domain. They are the explainable half of the match - a routing reason names the
  ones it found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property


@dataclass(frozen=True)
class Domain:
    """One subject domain."""

    key: str
    label: str
    description: str
    keywords: tuple[str, ...]

    @cached_property
    def pattern(self) -> re.Pattern[str]:
        """Every keyword as a whole word or phrase, case-insensitive.

        Bounded by "not a letter or digit" rather than ``\\b``, so "c++", "node.js"
        and "ci/cd" match as written and "ai" never matches inside "maintain".
        """
        alternatives = sorted((re.escape(word) for word in self.keywords), key=len, reverse=True)
        return re.compile(
            r"(?<![a-z0-9])(?:" + "|".join(alternatives) + r")(?![a-z0-9])", re.IGNORECASE
        )


DOMAINS: tuple[Domain, ...] = (
    Domain(
        "ai_ml",
        "AI / Machine Learning",
        "artificial intelligence, machine learning, deep learning, neural networks, natural "
        "language processing, computer vision, generative AI and large language models",
        (
            "artificial intelligence",
            "machine learning",
            "deep learning",
            "neural network",
            "neural networks",
            "natural language processing",
            "nlp",
            "computer vision",
            "generative ai",
            "gen ai",
            "large language model",
            "llm",
            "llms",
            "reinforcement learning",
            "tensorflow",
            "pytorch",
            "keras",
            "scikit-learn",
            "transformer",
            "transformers",
            "prompt engineering",
            "aiml",
            "ai/ml",
            "ai-ml",
            "ai",
            "ml",
            "image recognition",
            "speech recognition",
            "chatbot",
            "machine learning specialty",
            "ai engineer",
            "ai practitioner",
        ),
    ),
    Domain(
        "data_science",
        "Data Science / Analytics",
        "data science, data analytics, statistics, business intelligence, data visualisation "
        "and big data processing",
        (
            "data science",
            "data scientist",
            "data analytics",
            "data analysis",
            "data analyst",
            "statistics",
            "statistical",
            "pandas",
            "numpy",
            "tableau",
            "power bi",
            "business intelligence",
            "big data",
            "hadoop",
            "apache spark",
            "pyspark",
            "data visualization",
            "data visualisation",
            "data engineering",
            "etl",
            "data warehouse",
            "excel analytics",
        ),
    ),
    Domain(
        "web_frontend",
        "Web / Frontend Development",
        "front-end web development, user interfaces, HTML, CSS, JavaScript frameworks and "
        "responsive design",
        (
            "frontend",
            "front-end",
            "front end",
            "web development",
            "web developer",
            "web design",
            "html",
            "css",
            "javascript",
            "typescript",
            "react",
            "reactjs",
            "react.js",
            "angular",
            "vue",
            "vue.js",
            "next.js",
            "tailwind",
            "bootstrap",
            "responsive design",
            "ui development",
            "ui/ux",
            "ux design",
            "user interface",
        ),
    ),
    Domain(
        "backend_fullstack",
        "Backend / Full-Stack Development",
        "server-side development, APIs, databases behind web applications and full-stack "
        "frameworks",
        (
            "backend",
            "back-end",
            "back end",
            "full stack",
            "full-stack",
            "fullstack",
            "node.js",
            "nodejs",
            "express.js",
            "django",
            "flask",
            "fastapi",
            "spring boot",
            "rest api",
            "restful",
            "graphql",
            "microservices",
            "mern",
            "mean stack",
            "php",
            "laravel",
            ".net",
            "asp.net",
        ),
    ),
    Domain(
        "devops_cloud",
        "DevOps / Cloud",
        "cloud computing, DevOps, containers, infrastructure as code, continuous delivery and "
        "site reliability",
        (
            "devops",
            "cloud computing",
            "cloud practitioner",
            "solutions architect",
            "aws",
            "amazon web services",
            "azure",
            "microsoft azure",
            "google cloud",
            "gcp",
            "oci",
            "oracle cloud",
            "docker",
            "kubernetes",
            "k8s",
            "ci/cd",
            "jenkins",
            "terraform",
            "ansible",
            "linux administration",
            "site reliability",
            "sre",
            "serverless",
            "cloud engineer",
            "cloud architect",
            "openshift",
            "red hat",
        ),
    ),
    Domain(
        "cybersecurity",
        "Cybersecurity",
        "information security, ethical hacking, penetration testing, network defence, "
        "digital forensics and cryptography",
        (
            "cybersecurity",
            "cyber security",
            "information security",
            "ethical hacking",
            "ethical hacker",
            "penetration testing",
            "pentest",
            "vapt",
            "security+",
            "comptia security",
            "ceh",
            "cissp",
            "oscp",
            "cyber forensics",
            "digital forensics",
            "cryptography",
            "malware",
            "soc analyst",
            "threat intelligence",
            "network security",
            "bug bounty",
            "capture the flag",
            "ctf",
        ),
    ),
    Domain(
        "mobile",
        "Mobile App Development",
        "Android and iOS applications and cross-platform mobile frameworks",
        (
            "android",
            "ios",
            "flutter",
            "react native",
            "kotlin",
            "swift",
            "mobile app",
            "mobile application",
            "app development",
            "jetpack compose",
            "xamarin",
        ),
    ),
    Domain(
        "iot_embedded",
        "IoT / Embedded / Robotics",
        "internet of things, embedded systems, microcontrollers, sensors, automation and "
        "robotics hardware",
        (
            "iot",
            "internet of things",
            "embedded",
            "embedded systems",
            "arduino",
            "raspberry pi",
            "microcontroller",
            "esp32",
            "sensor",
            "sensors",
            "robotics",
            "robot",
            "drone",
            "plc",
            "automation",
            "actuator",
            "soil moisture",
            "smart home",
            "wearable",
            "firmware",
        ),
    ),
    Domain(
        "networking",
        "Networking",
        "computer networks, routing and switching, network administration and protocols",
        (
            "networking",
            "computer networks",
            "ccna",
            "ccnp",
            "cisco",
            "routing and switching",
            "tcp/ip",
            "network administration",
            "network engineer",
            "wireless networks",
            "sd-wan",
            "juniper",
            "jncia",
        ),
    ),
    Domain(
        "databases",
        "Databases",
        "database design and administration, SQL and NoSQL systems and data modelling",
        (
            "database",
            "databases",
            "dbms",
            "sql",
            "mysql",
            "postgresql",
            "mongodb",
            "nosql",
            "oracle database",
            "database administration",
            "data modelling",
            "data modeling",
            "pl/sql",
            "redis",
            "cassandra",
        ),
    ),
    Domain(
        "programming_dsa",
        "Programming / Data Structures",
        "programming languages, data structures and algorithms, competitive programming and "
        "problem solving",
        (
            "programming",
            "data structures",
            "algorithms",
            "competitive programming",
            "c++",
            "java",
            "python",
            "c programming",
            "problem solving",
            "hackerrank",
            "leetcode",
            "codechef",
            "codeforces",
            "object oriented programming",
            "oops",
            "coding contest",
        ),
    ),
    Domain(
        "blockchain",
        "Blockchain / Web3",
        "blockchain, distributed ledgers, smart contracts and decentralised applications",
        (
            "blockchain",
            "web3",
            "ethereum",
            "solidity",
            "smart contract",
            "smart contracts",
            "hyperledger",
            "cryptocurrency",
            "defi",
            "nft",
        ),
    ),
    Domain(
        "electronics",
        "Electronics / VLSI",
        "electronics, VLSI design, circuits, semiconductors, signal processing and "
        "communication systems",
        (
            "electronics",
            "vlsi",
            "circuit design",
            "semiconductor",
            "signal processing",
            "dsp",
            "verilog",
            "vhdl",
            "fpga",
            "pcb design",
            "analog",
            "communication systems",
        ),
    ),
    Domain(
        "management",
        "Management / Entrepreneurship",
        "business, management, marketing, finance, entrepreneurship and startups",
        (
            "management",
            "marketing",
            "digital marketing",
            "finance",
            "entrepreneurship",
            "startup",
            "business",
            "product management",
            "project management",
            "pmp",
            "six sigma",
            "supply chain",
            "human resources",
        ),
    ),
)

BY_KEY: dict[str, Domain] = {domain.key: domain for domain in DOMAINS}


def label_for(key: str) -> str:
    """A domain's label, or the key itself for one this build does not know."""
    domain = BY_KEY.get(key)
    return domain.label if domain else key


def catalogue() -> list[dict[str, str]]:
    """The list a screen offers."""
    return [{"key": domain.key, "label": domain.label} for domain in DOMAINS]


__all__ = ["BY_KEY", "DOMAINS", "Domain", "catalogue", "label_for"]
