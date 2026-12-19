from pydantic import BaseModel,Field,ConfigDict
from typing import Literal
from datetime import datetime
class Submit(BaseModel):
    urls:list[str]=Field(min_length=1,max_length=25)
    publishing_mode:Literal["automatic","manual"]="manual"
    visibility:Literal["public","unlisted","private"]="public"
    clipping_enabled:bool=True
    target_minutes:int=Field(default=20,ge=20,le=25)
    parts:int|None=Field(default=None,ge=1,le=50)
    publish_interval_minutes:int=Field(default=360,ge=360,le=360)
class Metadata(BaseModel):
    title:str=Field(min_length=1,max_length=100)
    description:str=Field(max_length=5000)
    hashtags:list[str]=Field(default_factory=list,max_length=30)
    tags:list[str]=Field(default_factory=list,max_length=30)
    category_id:str="22"
class Schedule(BaseModel): scheduled_at:datetime
class JobOut(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id:str;source_url:str;status:str;progress:int;stage:str
    title:str|None=None;description:str|None=None;duration:int|None=None
    width:int|None=None;height:int|None=None;file_size:int|None=None
    drive_verified:bool;youtube_url:str|None=None;visibility:str;publishing_mode:str="manual";error:str|None=None;created_at:datetime
    clipping_enabled:bool=True;clip_target_minutes:int=20;clip_parts:int|None=None;publish_interval_minutes:int=30;archived:bool=False
    drive_folder_url:str|None=None

class SegmentOut(BaseModel):
    id:str
    segment_number:int
    total_segments:int
    start_seconds:float
    end_seconds:float
    duration:float
    file_size:int|None=None
    width:int|None=None
    height:int|None=None
    codec:str|None=None
    processing_method:str|None=None
    processing_status:str
    upload_unconfirmed:bool=False
    metadata_review_required:bool=False
    progress:int=0
    drive_verified:bool
    youtube_url:str|None=None
    title:str|None=None
    description:str|None=None
    hashtags:list[str]|None=None
    tags:list[str]|None=None
    category_id:str|None=None
    thumbnail_text:str|None=None
    scheduled_at:datetime|None=None
    model_config=ConfigDict(from_attributes=True)

class CalendarItemOut(BaseModel):
    segment_id:str
    job_id:str
    segment_number:int
    total_segments:int
    title:str|None=None
    source_title:str|None=None
    source_url:str
    processing_status:str
    scheduled_at:datetime
    duration:float
    youtube_url:str|None=None
    drive_verified:bool=False
    model_config=ConfigDict(from_attributes=True)

class SegmentMetadata(BaseModel):
    title:str=Field(min_length=1,max_length=100)
    description:str=Field(max_length=5000)
    hashtags:list[str]=Field(default_factory=list,max_length=30)
    tags:list[str]=Field(default_factory=list,max_length=30)
    category_id:str="22"
    thumbnail_text:str|None=Field(default=None,max_length=120)
class SegmentSchedule(BaseModel):
    scheduled_at:datetime

class ClippingConfig(BaseModel):
    enabled:bool
    target_minutes:int=Field(default=20,ge=20,le=25)
    parts:int|None=Field(default=None,ge=1,le=50)

class WorkflowDefaults(BaseModel):
    publishing_mode:Literal["automatic","manual"]="manual"
    visibility:Literal["public","unlisted","private"]="public"
    clipping_enabled:bool=True
    parts:int=Field(default=2,ge=1,le=50)
    publish_interval_minutes:int=Field(default=360,ge=360,le=360)

class UnconfirmedResolution(BaseModel):
    youtube_video_id:str|None=Field(default=None,pattern=r"^[A-Za-z0-9_-]{11}$")
    confirmed_absent:bool=False
