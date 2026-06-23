import fitz
import sys
import os

def pdf_to_markdown(pdf_path: str, md_path: str = None) -> str:
    """Convertit un PDF en fichier Markdown"""
    
    if md_path is None:
        md_path = pdf_path.replace(".pdf", ".md")

    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    print(f"[PDF2MD] Total pages: {total_pages}")

    markdown = f"# Extracted from: {os.path.basename(pdf_path)}\n\n"

    for i in range(total_pages):
        page = doc[i]
        text = page.get_text()
        
        if text.strip():
            markdown += f"\n---\n## Page {i+1}\n\n"
            markdown += text.strip()
            markdown += "\n"

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(markdown)

    print(f"[PDF2MD] Saved to: {md_path}")
    print(f"[PDF2MD] Size: {len(markdown)} chars")
    return md_path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 pdf_to_md.py <file.pdf>")
        sys.exit(1)
    
    pdf_path = sys.argv[1]
    md_path = pdf_to_markdown(pdf_path)
    print(f"[PDF2MD] Done → {md_path}")
