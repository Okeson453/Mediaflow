import enum,uuid
from datetime import datetime,timezone
from sqlalchemy import String,Text,DateTime,Boolean,Integer,BigInteger,Float,ForeignKey,Enum,JSON,UniqueConstraint
from sqlalchemy.orm import Mapped,mapped_column,relationship
from .db import Base
def utcnow(): return datetime.now(timezone.utc)
class Status(str,enum.Enum):
    queued="queued";downloading="downloading";drive_uploading="drive_uploading";metadata="metadata"
    awaiting_approval="awaiting_approval";scheduled="scheduled";youtube_uploading="youtube_uploading"
    published="published";failed="failed";rejected="rejected";cancelled="cancelled";paused="paused"
class User(Base):
    __tablename__="users"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    email:Mapped[str]=mapped_column(String(320),unique=True,index=True)
    password_hash:Mapped[str]=mapped_column(String(255))
    is_active:Mapped[bool]=mapped_column(Boolean,default=True)
class OAuthConnection(Base):
    __tablename__="oauth_connections"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    user_id:Mapped[str]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    provider:Mapped[str]=mapped_column(String(30))
    encrypted_token:Mapped[str]=mapped_column(Text)
    __table_args__=(UniqueConstraint("user_id","provider"),)
class VideoJob(Base):
    __tablename__="video_jobs"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    user_id:Mapped[str]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    source_url:Mapped[str]=mapped_column(Text)
    submitted_source_url:Mapped[str|None]=mapped_column(Text)
    source_key:Mapped[str]=mapped_column(String(64),index=True)
    status:Mapped[Status]=mapped_column(Enum(Status),default=Status.queued,index=True)
    progress:Mapped[int]=mapped_column(Integer,default=0)
    stage:Mapped[str]=mapped_column(String(40),default="queued")
    error:Mapped[str|None]=mapped_column(Text)
    media_path:Mapped[str|None]=mapped_column(Text)
    thumbnail_path:Mapped[str|None]=mapped_column(Text)
    title:Mapped[str|None]=mapped_column(String(100))
    description:Mapped[str|None]=mapped_column(Text)
    source_description:Mapped[str|None]=mapped_column(Text)
    hashtags:Mapped[list|None]=mapped_column(JSON)
    tags:Mapped[list|None]=mapped_column(JSON)
    category_id:Mapped[str|None]=mapped_column(String(20))
    duration:Mapped[int|None]=mapped_column(Integer)
    width:Mapped[int|None]=mapped_column(Integer)
    height:Mapped[int|None]=mapped_column(Integer)
    codec:Mapped[str|None]=mapped_column(String(40))
    bitrate:Mapped[int|None]=mapped_column(Integer)
    file_size:Mapped[int|None]=mapped_column(BigInteger)
    checksum:Mapped[str|None]=mapped_column(String(64))
    drive_file_id:Mapped[str|None]=mapped_column(String(200))
    drive_verified:Mapped[bool]=mapped_column(Boolean,default=False)
    drive_original_file_id:Mapped[str|None]=mapped_column(String(200))
    drive_original_verified:Mapped[bool]=mapped_column(Boolean,default=False)
    youtube_video_id:Mapped[str|None]=mapped_column(String(40),unique=True)
    youtube_url:Mapped[str|None]=mapped_column(Text)
    visibility:Mapped[str]=mapped_column(String(20),default="public")
    publishing_mode:Mapped[str]=mapped_column(String(20),default="manual")
    clipping_enabled:Mapped[bool]=mapped_column(Boolean,default=True)
    clip_target_minutes:Mapped[int]=mapped_column(Integer,default=20)
    clip_parts:Mapped[int|None]=mapped_column(Integer,nullable=True)
    publish_interval_minutes:Mapped[int]=mapped_column(Integer,default=360)
    drive_folder_id:Mapped[str|None]=mapped_column(String(200))
    drive_videos_folder_id:Mapped[str|None]=mapped_column(String(200))
    drive_thumbnails_folder_id:Mapped[str|None]=mapped_column(String(200))
    drive_metadata_folder_id:Mapped[str|None]=mapped_column(String(200))
    archived:Mapped[bool]=mapped_column(Boolean,default=False)
    original_deleted:Mapped[bool]=mapped_column(Boolean,default=False)
    scheduled_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow)
    logs:Mapped[list["JobLog"]]=relationship(back_populates="job",cascade="all,delete-orphan")

    @property
    def drive_folder_url(self)->str|None:
        # Prefer the folder that contains this source's actual clip MP4s.
        folder_id=self.drive_videos_folder_id or self.drive_folder_id
        return f"https://drive.google.com/drive/folders/{folder_id}" if folder_id else None
class JobLog(Base):
    __tablename__="job_logs"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    job_id:Mapped[str]=mapped_column(ForeignKey("video_jobs.id",ondelete="CASCADE"),index=True)
    stage:Mapped[str]=mapped_column(String(40))
    message:Mapped[str]=mapped_column(Text)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow)
    job:Mapped[VideoJob]=relationship(back_populates="logs")
class AppSetting(Base):
    __tablename__="app_settings"
    key:Mapped[str]=mapped_column(String(100),primary_key=True)
    value:Mapped[str]=mapped_column(Text)

class OAuthState(Base):
    __tablename__="oauth_states"
    state:Mapped[str]=mapped_column(String(128),primary_key=True)
    user_id:Mapped[str]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))


class VideoSegment(Base):
    __tablename__="video_segments"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    job_id:Mapped[str]=mapped_column(ForeignKey("video_jobs.id",ondelete="CASCADE"),index=True)
    segment_number:Mapped[int]=mapped_column(Integer)
    total_segments:Mapped[int]=mapped_column(Integer)
    start_seconds:Mapped[float]=mapped_column(Float)
    end_seconds:Mapped[float]=mapped_column(Float)
    duration:Mapped[float]=mapped_column(Float)
    file_path:Mapped[str|None]=mapped_column(Text)
    file_size:Mapped[int|None]=mapped_column(BigInteger)
    width:Mapped[int|None]=mapped_column(Integer)
    height:Mapped[int|None]=mapped_column(Integer)
    codec:Mapped[str|None]=mapped_column(String(40))
    processing_method:Mapped[str|None]=mapped_column(String(30))
    checksum:Mapped[str|None]=mapped_column(String(64))
    processing_status:Mapped[str]=mapped_column(String(40),default="planned",index=True)
    progress:Mapped[int]=mapped_column(Integer,default=0)
    drive_file_id:Mapped[str|None]=mapped_column(String(200))
    drive_verified:Mapped[bool]=mapped_column(Boolean,default=False)
    thumbnail_drive_file_id:Mapped[str|None]=mapped_column(String(200))
    metadata_drive_file_id:Mapped[str|None]=mapped_column(String(200))
    youtube_video_id:Mapped[str|None]=mapped_column(String(40),unique=True)
    youtube_url:Mapped[str|None]=mapped_column(Text)
    title:Mapped[str|None]=mapped_column(String(100))
    description:Mapped[str|None]=mapped_column(Text)
    hashtags:Mapped[list|None]=mapped_column(JSON)
    tags:Mapped[list|None]=mapped_column(JSON)
    category_id:Mapped[str|None]=mapped_column(String(20))
    thumbnail_text:Mapped[str|None]=mapped_column(String(120))
    transcript_text:Mapped[str|None]=mapped_column(Text)
    thumbnail_path:Mapped[str|None]=mapped_column(Text)
    thumbnail_attempts:Mapped[int]=mapped_column(Integer,default=0,nullable=False)
    publish_attempts:Mapped[int]=mapped_column(Integer,default=0,nullable=False)
    metadata_review_required:Mapped[bool]=mapped_column(Boolean,default=False,nullable=False)
    drive_resumable_uri:Mapped[str|None]=mapped_column(Text)
    drive_resumable_progress:Mapped[int]=mapped_column(BigInteger,default=0)
    youtube_resumable_uri:Mapped[str|None]=mapped_column(Text)
    youtube_resumable_progress:Mapped[int]=mapped_column(BigInteger,default=0)
    upload_unconfirmed:Mapped[bool]=mapped_column(Boolean,default=False,nullable=False)
    scheduled_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow,onupdate=utcnow)
    __table_args__=(UniqueConstraint("job_id","segment_number",name="uq_video_segments_job_segment"),)

# Add relationship to VideoJob after model declaration to keep the existing schema compact.
VideoJob.segments=relationship("VideoSegment",backref="job",cascade="all,delete-orphan",order_by="VideoSegment.segment_number")
