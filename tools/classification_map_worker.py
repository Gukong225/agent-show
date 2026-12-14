"""Render predictions at verified pixel coordinates; standalone Python 3.8+ code."""
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname
from uuid import uuid4

COLORS = ["#3cb44b", "#a6d96a", "#00bfa5", "#176b35", "#b88654",
          "#2878c7", "#ef6c62", "#9b59b6", "#9a9a9a", "#f5c542",
          "#5e4fa2", "#e591c2", "#a9746e", "#00c4d6", "#e64b35"]


def render_classification_map(inputs, config, classes):
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    rasters = inputs["rasters"]
    if len(rasters) != 1 or rasters[0]["uri"] not in config["datasets"]:
        raise ValueError("分类图需要一个已注册的数据索引")
    entry = config["datasets"][rasters[0]["uri"]]
    if not entry.get("spatialIndexPath"):
        raise ValueError("缺少已验证的逐样本空间索引，无法生成空间分类图")
    base = Path(config["outputDir"]).resolve()
    uri = urlsplit(inputs["parameters"]["predictionsUri"])
    source = Path(url2pathname(uri.path)).resolve()
    if uri.scheme != "file" or uri.netloc or source.parent != base or source.suffix != ".npz":
        raise ValueError("仅允许读取本模型输出目录中的预测文件")
    with np.load(str(source), allow_pickle=False) as data:
        predictions = data["predictions"]
    with np.load(entry["spatialIndexPath"], allow_pickle=False) as spatial:
        coordinates, shape = spatial["coordinates"], spatial["shape"]
    if shape.shape != (2,) or not np.issubdtype(shape.dtype, np.integer) or np.any(shape <= 0) or np.prod(shape) > 25000000:
        raise ValueError("空间索引的栅格尺寸无效")
    if predictions.ndim != 1 or not len(predictions) or not np.issubdtype(predictions.dtype,np.integer) or not np.isin(predictions,np.arange(1,len(classes)+1)).all():
        raise ValueError("预测标签须为非空的 1–15 整数数组")
    if coordinates.shape != (len(predictions),2) or not np.issubdtype(coordinates.dtype,np.integer):
        raise ValueError("空间坐标数量或格式与分类预测不一致")
    if np.any(coordinates < 0) or np.any(coordinates >= shape) or len(np.unique(coordinates,axis=0)) != len(predictions):
        raise ValueError("空间坐标越界或重复")
    raster = np.zeros(tuple(shape), dtype=np.uint8)
    raster[coordinates[:,0],coordinates[:,1]] = predictions
    palette = np.array([[18,25,35]] + [list(bytes.fromhex(c[1:])) for c in COLORS],dtype=np.uint8)
    height, width = map(int,shape)
    canvas = Image.new("RGB", (max(width,1080),height+230), "#f5f7fa")
    canvas.paste(Image.fromarray(palette[raster],mode="RGB"),(0,60))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",16)
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",23)
    except OSError:
        font = title_font = ImageFont.load_default()
    draw.text((18,10),"HOUSTON  |  MFT LAND-COVER CLASSIFICATION",fill="#172b45",font=title_font)
    draw.text((18,39),"Test pixels only. Dark background = unpredicted / NoData. Pixel grid; no georeferencing.",fill="#516174",font=font)
    legend=[]
    for i,(label,color) in enumerate(zip(classes,COLORS)):
        x=18+(i//5)*(canvas.width//3); y=height+77+(i%5)*24
        draw.rectangle((x,y+2,x+17,y+17),fill=color)
        draw.text((x+27,y),"%02d  %s"%(i+1,label.replace("_"," ")),fill="#24354b",font=font)
        legend.append({"label":label,"classId":i+1,"color":color})
    image_id=uuid4().hex+".png"
    output=base/image_id
    canvas.save(str(output),format="PNG")
    labels_path=output.with_suffix(".labels.npz")
    np.savez_compressed(str(labels_path),labels=raster,nodata=np.array(0))
    return {"summary":"已生成 Houston 地物分类图，按空间索引绘制 %d 个预测像素，含 15 类图例；未预测区域为 NoData。"%len(predictions),
            "synthetic":False,"payload":{"imageId":image_id,"imageUri":output.as_uri(),
            "labelsUri":labels_path.as_uri(),"width":canvas.width,"height":canvas.height,
            "rasterShape":[height,width],"mappedPixelCount":len(predictions),"nodata":0,
            "legend":legend,"scope":"test_pixels_only","georeferenced":False,
            "sourcePredictionsUri":source.as_uri(),"spatialIndexPath":entry["spatialIndexPath"]}}
