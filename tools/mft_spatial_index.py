"""Offline preparation: recover coordinates by matching full HSI patches.

This does not infer coordinates from labels alone. Every 11x11x144 patch must
match the normalized reference image, be spatially unique, and agree with labels.
Run in the model environment before enabling map generation for a new dataset.
"""
import argparse
from pathlib import Path


def build_index(reference_hsi, reference_labels, patches_path, labels_path, output):
    import numpy as np
    from scipy.io import loadmat
    from scipy.spatial import cKDTree
    raw = loadmat(reference_hsi)["HSI_data"].astype(float)
    low, high = raw.min((0,1)), raw.max((0,1))
    if np.any(high == low):
        raise ValueError("存在常量波段，须明确训练归一化约定")
    raw = (raw-low)/(high-low)
    mask = loadmat(reference_labels)["All_Label"]
    patches = loadmat(patches_path)["Data"]
    labels = loadmat(labels_path)["Data"].reshape(-1)
    if patches.shape[1:] != (11,11,144) or len(labels) != len(patches):
        raise ValueError("patch 或标签形状无效")
    rc = np.argwhere(mask > 0)
    tree = cKDTree(raw[rc[:,0],rc[:,1]])
    padded = {"edge": np.pad(raw,((5,5),(5,5),(0,0)),mode="edge")}
    coordinates = []
    modes_used = set()
    for i,patch in enumerate(patches):
        candidates = tree.query_ball_point(patch[5,5],r=1e-10)
        matches = set()
        for candidate in candidates:
            row,col = rc[candidate]
            for mode in ("edge","symmetric","reflect","constant"):
                if mode not in padded:
                    padded[mode] = np.pad(raw,((5,5),(5,5),(0,0)),mode=mode)
                if np.max(np.abs(padded[mode][row:row+11,col:col+11]-patch)) < 1e-10:
                    matches.add(candidate)
                    modes_used.add(mode)
                    break
        if len(matches) != 1:
            raise ValueError("第 %d 个 patch 无法唯一匹配：%d 个候选匹配"%(i,len(matches)))
        coordinates.append(rc[next(iter(matches))])
    coordinates = np.array(coordinates)
    if len(np.unique(coordinates,axis=0)) != len(patches):
        raise ValueError("恢复的坐标重复")
    if not np.all(mask[coordinates[:,0],coordinates[:,1]] == labels):
        raise ValueError("恢复坐标与测试标签不一致")
    Path(output).parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(output,coordinates=coordinates,shape=np.array(mask.shape),
                        matching_method="full_11x11x144_patch_perband_minmax",
                        padding_modes=",".join(sorted(modes_used)),sample_count=len(patches))
    print("VERIFIED_SPATIAL_INDEX", output, "samples", len(patches), "padding", modes_used, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("reference-hsi","reference-labels","patches","labels","output"):
        parser.add_argument("--"+name,required=True)
    args = parser.parse_args()
    build_index(args.reference_hsi,args.reference_labels,args.patches,args.labels,args.output)
