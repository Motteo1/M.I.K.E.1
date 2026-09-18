import { useState } from "react";

interface UploadableFile {
  name: string;
  size: number;
  type: string;
}

interface Props {
  onUpload: (files: UploadableFile[]) => void;
}

export function UploadWidget({ onUpload }: Props) {
  const [files, setFiles] = useState<UploadableFile[]>([]);

  const pick = (selected: FileList | null) => {
    if (!selected) return;
    setFiles(
      Array.from(selected).map((f) => ({ name: f.name, size: f.size, type: f.type })),
    );
  };

  return (
    <div className="upload-widget">
      <label>
        Files
        <input
          type="file"
          multiple
          onChange={(e) => pick(e.target.files)}
          aria-label="Files"
        />
      </label>
      <ul className="selected-files">
        {files.map((f) => (
          <li key={f.name}>{f.name}</li>
        ))}
      </ul>
      <button
        type="button"
        disabled={files.length === 0}
        onClick={() => {
          onUpload(files);
          setFiles([]);
        }}
      >
        Upload
      </button>
    </div>
  );
}
