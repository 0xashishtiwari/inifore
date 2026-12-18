package main

import (
	"bytes"

	"github.com/aws/aws-sdk-go/aws"
	"github.com/aws/aws-sdk-go/service/s3"
)

func uploadReport(svc *s3.S3, data []byte) error {
	// Official AWS SDK, actually invoked.
	_, err := svc.PutObject(&s3.PutObjectInput{
		Bucket: aws.String("acme-reports"),
		Key:    aws.String("daily.json"),
		Body:   bytes.NewReader(data),
	})
	return err
}
