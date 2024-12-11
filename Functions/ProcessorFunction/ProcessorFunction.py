import logging
import azure.functions as func

def main(blob: func.InputStream):
    logging.info(f"Python Blob trigger function processed blob\n"
                 f"Name: {blob.name}\n"
                 f"Blob Size: {blob.length} bytes")

    try:
        blob_content = blob.read().decode('utf-8')
        logging.info(f"Blob content: {blob_content}")
    except Exception as e:
        logging.error(f"An error occurred while processing the blob: {str(e)}")
